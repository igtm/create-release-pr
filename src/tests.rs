use super::*;
use std::fmt::Write;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

const DATE: &str = "2026-11-01T12:00:00+00:00";

#[derive(Clone, Copy, Debug)]
enum PrState {
    NoRef,
    Open,
    Merged,
    Closed,
    Unknown,
}

const STATES: [PrState; 5] = [
    PrState::NoRef,
    PrState::Open,
    PrState::Merged,
    PrState::Closed,
    PrState::Unknown,
];

fn candidate(hash: &str, children: Vec<MergeCandidate>) -> MergeCandidate {
    MergeCandidate {
        hash: hash.to_owned(),
        ids: vec![],
        date: DATE.to_owned(),
        children,
    }
}

#[test]
fn release_body_matches_the_model_for_all_pr_states_and_base_memberships() {
    // PRs 2 and 4 point to the same commit. The Git ref listing puts 4 last.
    let hashes = ["aaaa", "bbbb", "cccc", "bbbb"];
    let checked_body = format!("  - [X] #3 @author `{DATE}`\r\n");
    for parent in STATES {
        for first_child in STATES {
            for second_child in STATES {
                for same_head_pr in STATES {
                    let states = [parent, first_child, second_child, same_head_pr];
                    for base_mask in 0..8 {
                        let in_base = |hash: &str| {
                            let index = hashes.iter().position(|item| *item == hash).unwrap();
                            base_mask & (1 << index) != 0
                        };
                        let mut groups = [candidate(
                            hashes[0],
                            vec![candidate(hashes[1], vec![]), candidate(hashes[2], vec![])],
                        )];
                        let mut refs = String::new();
                        let mut authors = HashMap::new();
                        let mut expected_ids = [None; 3];

                        for (index, (state, hash)) in states.into_iter().zip(hashes).enumerate() {
                            let id = index as u64 + 1;
                            let (state, merged) = match state {
                                PrState::NoRef => continue,
                                PrState::Open => (Some(IssueState::Open), false),
                                PrState::Merged => (Some(IssueState::Closed), true),
                                PrState::Closed => (Some(IssueState::Closed), false),
                                PrState::Unknown => (None, false),
                            };
                            writeln!(refs, "{hash}\trefs/pull/{id}/head").unwrap();
                            authors.insert(
                                id,
                                is_release_candidate(state, merged).then(|| "author".to_owned()),
                            );
                        }

                        // Specification: one row per ahead-of-base commit with an open or merged
                        // PR, using the last eligible ref when several PRs share the commit.
                        for (slot, ref_indices) in
                            [[0][..].as_ref(), &[3, 1], &[2]].into_iter().enumerate()
                        {
                            if !in_base(hashes[slot]) {
                                expected_ids[slot] =
                                    ref_indices.iter().find_map(|&index| match states[index] {
                                        PrState::Open | PrState::Merged => Some(index + 1),
                                        _ => None,
                                    });
                            }
                        }
                        let mut expected = String::new();
                        for (slot, id) in expected_ids.into_iter().enumerate() {
                            if let Some(id) = id {
                                let indent = if slot > 0 && expected_ids[0].is_some() {
                                    "  "
                                } else {
                                    ""
                                };
                                let check = if id == 3 { 'x' } else { ' ' };
                                writeln!(expected, "{indent}- [{check}] #{id} @author `{DATE}`")
                                    .unwrap();
                            }
                        }
                        assign_pr_refs(&mut groups, &refs, |hash| Ok(in_base(hash))).unwrap();
                        assert_eq!(
                            release_body(&groups, &authors, Some(&checked_body)),
                            expected,
                            "PR states {states:?}, base mask {base_mask:03b}",
                        );
                    }
                }
            }
        }
    }
}

#[test]
fn promoted_child_stays_top_level_between_groups() {
    let mut groups = [
        candidate("aaaa", vec![]),
        candidate("bbbb", vec![candidate("cccc", vec![])]),
        candidate("dddd", vec![candidate("eeee", vec![])]),
    ];
    let refs = "aaaa\trefs/pull/1/head\nbbbb\trefs/pull/2/head\ncccc\trefs/pull/3/head\ndddd\trefs/pull/4/head\neeee\trefs/pull/5/head\n";
    assign_pr_refs(&mut groups, refs, |_| Ok(false)).unwrap();
    let authors = HashMap::from([
        (1, Some("first".to_owned())),
        (2, None),
        (3, Some(String::new())),
        (4, Some("last".to_owned())),
        (5, Some("child".to_owned())),
    ]);
    let previous = format!("some text - [x] #1 @first `{DATE}`\n");
    assert_eq!(
        release_body(&groups, &authors, Some(&previous)),
        format!("- [ ] #1 @first `{DATE}`\n- [ ] #3 @ `{DATE}`\n- [ ] #4 @last `{DATE}`\n  - [ ] #5 @child `{DATE}`\n"),
    );
}

struct TestRepo(PathBuf);

impl TestRepo {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let unique = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let path = std::env::temp_dir().join(format!(
            "create-release-pr-{}-{unique}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        std::fs::create_dir(&path).unwrap();
        let repo = Self(path);
        repo.git(&["init", "--quiet"]);
        // Keep the user's global signing settings out of throwaway commits.
        repo.git(&["config", "commit.gpgsign", "false"]);
        repo.git(&["config", "tag.gpgsign", "false"]);
        repo
    }

    fn git(&self, args: &[&str]) -> String {
        git_output(&self.0, args).unwrap().trim().to_owned()
    }

    fn commit(&self, tree: &str, day: usize, parents: &[&str]) -> String {
        let date = format!("2025-01-{:02}T12:00:00Z", day % 28 + 1);
        let mut git = Command::new("git");
        git.current_dir(&self.0)
            .env("GIT_AUTHOR_NAME", "Test")
            .env("GIT_AUTHOR_EMAIL", "test@example.com")
            .env("GIT_COMMITTER_NAME", "Test")
            .env("GIT_COMMITTER_EMAIL", "test@example.com")
            .env("GIT_AUTHOR_DATE", &date)
            .env("GIT_COMMITTER_DATE", &date)
            .args(["commit-tree", tree, "-m", &format!("commit {day}")]);
        for parent in parents {
            git.args(["-p", parent]);
        }
        let output = git.output().unwrap();
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        String::from_utf8(output.stdout).unwrap().trim().to_owned()
    }

    fn update_refs(&self, refs: &[(String, &str)]) {
        let mut input = String::new();
        for (name, hash) in refs {
            writeln!(input, "update {name} {hash}").unwrap();
        }
        let mut child = Command::new("git")
            .current_dir(&self.0)
            .args(["update-ref", "--stdin"])
            .stdin(std::process::Stdio::piped())
            .spawn()
            .unwrap();
        std::io::Write::write_all(child.stdin.as_mut().unwrap(), input.as_bytes()).unwrap();
        assert!(child.wait().unwrap().success());
    }
}

impl Drop for TestRepo {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[test]
fn nested_merge_stays_with_the_merge_that_introduced_it() {
    let repo = TestRepo::new();
    let tree = repo.git(&["write-tree"]);
    let commit = |day: usize, parents: &[&str]| repo.commit(&tree, day, parents);
    let base = commit(1, &[]);
    let first_head = commit(2, &[&base]);
    let nested_head = commit(3, &[&base]);
    let nested_merge = commit(4, &[&base, &nested_head]);
    let first_merge = commit(5, &[&base, &first_head]);
    let last_merge = commit(6, &[&first_merge, &nested_merge]);

    repo.git(&["remote", "add", "origin", "."]);
    repo.update_refs(&[
        ("refs/remotes/origin/base".to_owned(), &base),
        ("refs/remotes/origin/head".to_owned(), &last_merge),
        ("refs/pull/1/head".to_owned(), &first_head),
        ("refs/pull/2/head".to_owned(), &nested_head),
        ("refs/pull/3/head".to_owned(), &nested_merge),
    ]);
    let groups = get_diff_pr(&repo.0, "base", "head").unwrap();
    assert_eq!(groups.len(), 2);
    assert_eq!(groups[0].ids, [3]);
    assert_eq!(groups[0].children.len(), 1);
    assert_eq!(groups[0].children[0].ids, [2]);
    assert_eq!(groups[1].ids, [1]);
    assert!(groups[1].children.is_empty());
    assert!(get_diff_pr(&repo.0, "missing-base", "head").is_err());
}

/// Deterministic xorshift generator, so a failing seed can be replayed without a new dependency.
struct Rng(u64);

impl Rng {
    fn below(&mut self, bound: usize) -> usize {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        (self.0 % bound as u64) as usize
    }
}

/// Every commit reachable from `start`, computed from the generated parent lists, not from Git.
fn reachable(parents: &[Vec<usize>], start: usize) -> Vec<bool> {
    let mut seen = vec![false; parents.len()];
    let mut stack = vec![start];
    while let Some(commit) = stack.pop() {
        if !std::mem::replace(&mut seen[commit], true) {
            stack.extend(&parents[commit]);
        }
    }
    seen
}

#[test]
fn release_body_lists_each_unreleased_merged_pr_once_for_random_histories() {
    const COMMITS: usize = 14;
    let repo = TestRepo::new();
    let tree = repo.git(&["write-tree"]);
    repo.git(&["remote", "add", "origin", "."]);
    let authors: HashMap<u64, Option<String>> = (1..=COMMITS as u64)
        .map(|id| (id, Some("author".to_owned())))
        .collect();

    for seed in 1..=60u64 {
        let mut rng = Rng(seed.wrapping_mul(0x9e37_79b9_7f4a_7c15) | 1);
        // Commit i may only point to earlier commits, so every history is a valid DAG.
        let mut parents: Vec<Vec<usize>> = vec![vec![]];
        for commit in 1..COMMITS {
            let mut list = vec![rng.below(commit)];
            for _ in 0..[0, 0, 1, 1, 2][rng.below(5)] {
                let side = rng.below(commit);
                if !list.contains(&side) {
                    list.push(side);
                }
            }
            parents.push(list);
        }
        let mut hashes: Vec<String> = Vec::new();
        for (index, list) in parents.iter().enumerate() {
            let list: Vec<&str> = list.iter().map(|&parent| hashes[parent].as_str()).collect();
            hashes.push(repo.commit(&tree, index, &list));
        }
        let head = COMMITS - 1 - rng.below(3);
        let base = rng.below(head + 1);
        let mut refs = vec![
            ("refs/remotes/origin/base".to_owned(), hashes[base].as_str()),
            ("refs/remotes/origin/head".to_owned(), hashes[head].as_str()),
        ];
        // PR n points to commit n - 1.
        refs.extend(
            hashes
                .iter()
                .enumerate()
                .map(|(index, hash)| (format!("refs/pull/{}/head", index + 1), hash.as_str())),
        );
        repo.update_refs(&refs);

        let in_head = reachable(&parents, head);
        let in_base = reachable(&parents, base);
        let unreleased = |commit: usize| in_head[commit] && !in_base[commit];
        // A PR belongs in the release when a merge brought it into the head and it is not yet in base.
        let expected: HashSet<usize> = (0..COMMITS)
            .filter(|&merge| unreleased(merge))
            .flat_map(|merge| parents[merge].iter().skip(1).copied())
            .filter(|&side| !in_base[side])
            .collect();

        let groups = get_diff_pr(&repo.0, "base", "head").unwrap();
        let body = release_body(&groups, &authors, None);
        let context = format!("seed {seed}, base {base}, head {head}, parents {parents:?}\n{body}");
        let mut rows = Vec::new();
        for line in body.lines() {
            let nested = line.starts_with("  - [ ] #");
            let id = line
                .trim_start()
                .strip_prefix("- [ ] #")
                .and_then(|task| task.split_once(' '))
                .and_then(|(id, _)| id.parse::<usize>().ok())
                .unwrap_or_else(|| panic!("unexpected row {line:?}\n{context}"));
            rows.push((nested, id - 1));
        }

        let listed: Vec<usize> = rows.iter().map(|&(_, commit)| commit).collect();
        let unique: HashSet<usize> = listed.iter().copied().collect();
        assert_eq!(unique.len(), listed.len(), "duplicate PR\n{context}");
        assert_eq!(unique, expected, "listed PRs differ\n{context}");

        let mut group = None;
        for &(nested, commit) in &rows {
            if nested {
                let parent = group.unwrap_or_else(|| panic!("orphan child\n{context}"));
                assert!(
                    reachable(&parents, parent)[commit],
                    "child {commit} is not part of group {parent}\n{context}"
                );
            } else {
                group = Some(commit);
            }
        }
    }
}

#[test]
fn shallow_clone_is_rejected_before_reading_history() {
    let origin = TestRepo::new();
    let tree = origin.git(&["write-tree"]);
    let first = origin.commit(&tree, 1, &[]);
    let second = origin.commit(&tree, 2, &[&first]);
    origin.update_refs(&[("refs/heads/main".to_owned(), &second)]);
    assert!(ensure_full_history(&origin.0).is_ok());

    let clone = TestRepo::new();
    let url = format!("file://{}", origin.0.display());
    clone.git(&["fetch", "--quiet", "--depth", "1", &url, "refs/heads/main"]);
    let error = ensure_full_history(&clone.0).unwrap_err().to_string();
    assert!(error.contains("fetch-depth: 0"), "{error}");
}

#[test]
fn merge_method_flags_require_merge_and_exclude_each_other() {
    let parse = |extra: &[&str]| {
        let mut args = vec!["create-release-pr", "--base", "main", "--head", "develop"];
        args.extend_from_slice(extra);
        Args::try_parse_from(args)
    };
    for flags in [
        &["--merge"][..],
        &["--merge", "--merge-squash"],
        &["--merge", "--merge-rebase"],
    ] {
        assert!(parse(flags).is_ok(), "{flags:?}");
    }
    for flags in [
        &["--merge-squash"][..],
        &["--merge-rebase"],
        &["--merge", "--merge-squash", "--merge-rebase"],
    ] {
        assert!(parse(flags).is_err(), "{flags:?}");
    }
}

#[test]
fn github_origin_accepts_clone_url_forms_and_rejects_other_paths() {
    for origin in [
        "https://github.com/example/cli.github-tools.git",
        "http://github.com/example/cli.github-tools",
        "git@github.com:example/cli.github-tools.git\r\n",
        "ssh://git@github.com/example/cli.github-tools.git",
        "ssh://git@github.com:22/example/cli.github-tools.git",
        "ssh://git@ssh.github.com:443/example/cli.github-tools.git",
    ] {
        assert_eq!(
            parse_github_origin(origin).unwrap(),
            ("example", "cli.github-tools")
        );
    }
    for origin in [
        "git@github.com:example",
        "https://github.com.example.org/example/cli",
        "https://github.com/example/cli/issues",
        "https://github.com/example/.git",
        "https://github.com//cli",
    ] {
        assert!(parse_github_origin(origin).is_err(), "{origin}");
    }
}
