use super::*;
use std::fmt::Write;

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

#[test]
fn nested_merge_stays_with_the_merge_that_introduced_it() {
    use std::path::PathBuf;
    use std::time::{SystemTime, UNIX_EPOCH};

    struct TestRepo(PathBuf);
    impl Drop for TestRepo {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let path =
        std::env::temp_dir().join(format!("create-release-pr-{}-{unique}", std::process::id()));
    std::fs::create_dir(&path).unwrap();
    let repo = TestRepo(path);
    let git = |args: &[&str]| git_output(&repo.0, args).unwrap().trim().to_owned();
    git(&["init", "--quiet"]);
    let tree = git(&["write-tree"]);

    let commit = |day: u8, parents: &[&str]| {
        let date = format!("2025-01-{day:02}T12:00:00Z");
        let mut git = Command::new("git");
        git.current_dir(&repo.0)
            .env("GIT_AUTHOR_NAME", "Test")
            .env("GIT_AUTHOR_EMAIL", "test@example.com")
            .env("GIT_COMMITTER_NAME", "Test")
            .env("GIT_COMMITTER_EMAIL", "test@example.com")
            .env("GIT_AUTHOR_DATE", &date)
            .env("GIT_COMMITTER_DATE", &date)
            .args(["commit-tree", &tree, "-m", &date]);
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
    };
    let base = commit(1, &[]);
    let first_head = commit(2, &[&base]);
    let nested_head = commit(3, &[&base]);
    let nested_merge = commit(4, &[&base, &nested_head]);
    let first_merge = commit(5, &[&base, &first_head]);
    let last_merge = commit(6, &[&first_merge, &nested_merge]);

    git(&["remote", "add", "origin", "."]);
    for (name, hash) in [
        ("refs/remotes/origin/base", &base),
        ("refs/remotes/origin/head", &last_merge),
        ("refs/pull/1/head", &first_head),
        ("refs/pull/2/head", &nested_head),
        ("refs/pull/3/head", &nested_merge),
    ] {
        git(&["update-ref", name, hash]);
    }
    let groups = get_diff_pr(&repo.0, "base", "head").unwrap();
    assert_eq!(groups.len(), 2);
    assert_eq!(groups[0].ids, [3]);
    assert_eq!(groups[0].children.len(), 1);
    assert_eq!(groups[0].children[0].ids, [2]);
    assert_eq!(groups[1].ids, [1]);
    assert!(groups[1].children.is_empty());
    assert!(get_diff_pr(&repo.0, "missing-base", "head").is_err());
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
