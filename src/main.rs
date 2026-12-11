use clap::Parser;
use octocrab::models::IssueState;
use octocrab::{params, Octocrab};
use regex::Regex;
use std::collections::{hash_map::Entry, HashMap, HashSet};
use std::error::Error;
use std::io;
use std::path::Path;
use std::process::{Command, ExitCode};
use std::sync::LazyLock;
use std::time::Duration;

#[cfg(test)]
mod tests;

static RE_GIT_LS_REMOTE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new("^(?P<hash>\\w*)\\s*refs/pull/(?P<prid>\\d+)/head$").unwrap());

/// Create or update a release pull request.
#[derive(Parser, Debug)]
#[command(author, version, about, long_about = None)]
struct Args {
    /// base branch of pull request
    #[arg(short, long)]
    base: String,

    /// head branch of pull request
    #[arg(short = 'H', long)]
    head: String,

    /// merge a pull request
    #[arg(long, default_value_t = false)]
    merge: bool,

    /// merge a pull request with squash (requires --merge)
    #[arg(
        long,
        default_value_t = false,
        requires = "merge",
        conflicts_with = "merge_rebase"
    )]
    merge_squash: bool,

    /// merge a pull request with rebase (requires --merge)
    #[arg(long, default_value_t = false, requires = "merge")]
    merge_rebase: bool,

    /// skip fetching origin before executing
    #[arg(long, default_value_t = false)]
    no_fetch: bool,
}

#[tokio::main]
async fn main() -> ExitCode {
    let args = Args::parse();
    match run(args).await {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("Error: {}", error_chain(error.as_ref()));
            ExitCode::FAILURE
        }
    }
}

/// Show each cause once, without the backtraces that the Debug format would print.
fn error_chain(error: &(dyn Error + 'static)) -> String {
    let mut message = error.to_string();
    let mut source = error.source();
    while let Some(cause) = source {
        let text = cause.to_string();
        if !message.contains(&text) {
            message.push_str(": ");
            message.push_str(&text);
        }
        source = cause.source();
    }
    message
}

async fn run(args: Args) -> Result<(), Box<dyn Error>> {
    let worktree = Path::new(".");
    let origin = git_output(worktree, &["remote", "get-url", "origin"])?;
    let (owner, repo) = parse_github_origin(&origin)?;
    ensure_full_history(worktree)?;
    if !args.no_fetch {
        git_output(worktree, &["fetch", "origin"])?;
    }

    let head = args.head.as_str();
    let base = args.base.as_str();
    let groups = get_diff_pr(worktree, base, head)?;

    let github_client = get_github_client()?;
    let pulls = github_client.pulls(owner, repo);
    let mut authors = HashMap::new();
    for id in groups.iter().flat_map(|group| {
        std::iter::once(group)
            .chain(&group.children)
            .flat_map(|candidate| candidate.ids.iter().copied())
    }) {
        if let Entry::Vacant(entry) = authors.entry(id) {
            let pr = pulls.get(id).await?;
            let author = is_release_candidate(pr.state, pr.merged_at.is_some())
                .then(|| pr.user.map_or_else(String::new, |user| user.login));
            entry.insert(author);
        }
    }

    let existing = pulls
        .list()
        .state(params::State::Open)
        .head(format!("{owner}:{head}"))
        .base(base)
        .sort(params::pulls::Sort::Created)
        .direction(params::Direction::Descending)
        .per_page(1)
        .send()
        .await?
        .take_items()
        .into_iter()
        .next();

    let previous_body = existing.as_ref().and_then(|pr| pr.body.as_deref());
    let body = release_body(&groups, &authors, previous_body);

    let target_id = if let Some(existing) = existing {
        pulls.update(existing.number).body(body).send().await?;

        if let Some(html_url) = &existing.html_url {
            println!(
                "existing PullRequest was successfully updated: {}",
                html_url.as_str()
            );
        }
        existing.number
    } else {
        let title = format!("{base} from {head}");
        let created = pulls.create(title, head, base).body(body).send().await?;

        if let Some(html_url) = &created.html_url {
            println!(
                "new PullRequest was successfully created: {}",
                html_url.as_str()
            );
        }
        created.number
    };

    if args.merge {
        let mut method = params::pulls::MergeMethod::Merge;
        if args.merge_rebase {
            method = params::pulls::MergeMethod::Rebase;
        } else if args.merge_squash {
            method = params::pulls::MergeMethod::Squash;
        }
        let merge = pulls.merge(target_id).method(method).send().await?;
        if !merge.merged {
            let reason = merge.message.as_deref().unwrap_or("no reason provided");
            return Err(io::Error::other(format!(
                "GitHub did not merge PR #{target_id}: {reason}"
            ))
            .into());
        }

        println!("  and successfully merged ({:?})", method);
    }

    Ok(())
}

struct MergeCandidate {
    ids: Vec<u64>,
    date: String,
    hash: String,
    children: Vec<MergeCandidate>,
}

fn is_release_candidate(state: Option<IssueState>, merged: bool) -> bool {
    merged || state == Some(IssueState::Open)
}

fn release_body(
    groups: &[MergeCandidate],
    authors: &HashMap<u64, Option<String>>,
    previous_body: Option<&str>,
) -> String {
    let checked: HashSet<_> = previous_body
        .unwrap_or_default()
        .lines()
        .filter_map(|line| {
            let line = line.trim_start();
            let task = line
                .strip_prefix("- [x] #")
                .or_else(|| line.strip_prefix("- [X] #"))?;
            let (id, _metadata) = task.split_once(" @")?;
            id.parse::<u64>().ok()
        })
        .collect();
    let mut displayed = HashSet::new();
    let mut body = String::new();
    let mut append_task = |candidate: &MergeCandidate, indent: &str| {
        // Preserve the previous ref preference among eligible PRs with the same head.
        let selected = candidate
            .ids
            .iter()
            .rev()
            .find_map(|id| Some((id, authors.get(id)?.as_deref()?)));
        let Some((id, author)) = selected else {
            return false;
        };
        if !displayed.insert(*id) {
            return false;
        }
        let task = format!("{id} @{author} `{}`", candidate.date);
        let check = if checked.contains(id) { 'x' } else { ' ' };
        body.push_str(&format!("{indent}- [{check}] #{task}\n"));
        true
    };

    for group in groups {
        let indent = if append_task(group, "") { "  " } else { "" };
        for child in &group.children {
            append_task(child, indent);
        }
    }
    body
}

fn get_diff_pr(repo: &Path, base: &str, head: &str) -> io::Result<Vec<MergeCandidate>> {
    let base = format!("origin/{base}");
    let head = format!("origin/{head}");
    let mut groups = merge_groups(repo, &base, &head)?;
    let refs = git_output(repo, &["ls-remote", "origin", "pull/*/head"])?;
    assign_pr_refs(&mut groups, &refs, |hash| is_in_base(repo, hash, &base))?;
    Ok(groups)
}

fn merge_groups(repo: &Path, base: &str, head: &str) -> io::Result<Vec<MergeCandidate>> {
    const FORMAT: &str = "--format=%P%x09%cI";
    let first_parent_merges = git_output(
        repo,
        &[
            "log",
            "--first-parent",
            "--merges",
            "--no-show-signature",
            FORMAT,
            &format!("{base}..{head}"),
            "--",
        ],
    )?;
    let mut groups = Vec::new();
    for line in first_parent_merges.lines() {
        let (mut parents, date) = merge_fields(line);
        let mut excluded = vec![base, parents.next().expect("merge has a first parent")];
        for side in parents {
            // A shared commit introduced by an earlier parent belongs to that parent's group.
            let mut args = vec![
                "log",
                "--topo-order",
                "--merges",
                "--no-show-signature",
                FORMAT,
                side,
                "--not",
            ];
            args.extend(excluded.iter().copied());
            args.push("--");
            let children = git_output(repo, &args)?;
            let mut group = merge_candidate(side, date);
            group.children = children
                .lines()
                .flat_map(|line| {
                    let (parents, date) = merge_fields(line);
                    parents.skip(1).map(move |side| merge_candidate(side, date))
                })
                .collect();
            groups.push(group);
            excluded.push(side);
        }
    }
    Ok(groups)
}

fn merge_fields(line: &str) -> (std::str::SplitWhitespace<'_>, &str) {
    let (parents, date) = line
        .split_once('\t')
        .expect("git log contains merge parents and date");
    (parents.split_whitespace(), date)
}

fn merge_candidate(hash: &str, date: &str) -> MergeCandidate {
    MergeCandidate {
        hash: hash.to_owned(),
        ids: Vec::new(),
        date: date.to_owned(),
        children: Vec::new(),
    }
}

fn assign_pr_refs(
    groups: &mut [MergeCandidate],
    refs: &str,
    mut in_base: impl FnMut(&str) -> io::Result<bool>,
) -> io::Result<()> {
    let mut by_hash: HashMap<_, Vec<u64>> = HashMap::new();
    for parts in refs
        .lines()
        .filter_map(|line| RE_GIT_LS_REMOTE.captures(line))
    {
        by_hash
            .entry(parts.name("hash").unwrap().as_str())
            .or_default()
            .push(parts["prid"].parse().unwrap());
    }

    for (hash, ids) in groups.iter_mut().flat_map(|group| {
        std::iter::once((&group.hash, &mut group.ids)).chain(
            group
                .children
                .iter_mut()
                .map(|child| (&child.hash, &mut child.ids)),
        )
    }) {
        if let Some(matches) = by_hash.get(hash.as_str()) {
            if !in_base(hash)? {
                ids.clone_from(matches);
            }
        }
    }
    Ok(())
}

fn is_in_base(repo: &Path, hash: &str, base: &str) -> io::Result<bool> {
    let args = ["merge-base", "--is-ancestor", hash, base];
    let output = git_command(repo).args(args).output()?;
    match output.status.code() {
        Some(0) => Ok(true),
        Some(1) => Ok(false),
        _ => Err(git_error(&args, &output.stderr)),
    }
}

/// A shallow clone hides merges and ancestry, which would silently empty the release body.
fn ensure_full_history(repo: &Path) -> io::Result<()> {
    if git_output(repo, &["rev-parse", "--is-shallow-repository"])?.trim() == "true" {
        return Err(io::Error::other(
            "the repository is a shallow clone, so merged PRs cannot be listed reliably; \
             run `git fetch --unshallow origin` or set `fetch-depth: 0` in actions/checkout",
        ));
    }
    Ok(())
}

fn git_output(repo: &Path, args: &[&str]) -> io::Result<String> {
    let output = git_command(repo).args(args).output()?;
    if !output.status.success() {
        return Err(git_error(args, &output.stderr));
    }
    String::from_utf8(output.stdout)
        .map_err(|error| io::Error::new(io::ErrorKind::InvalidData, error))
}

fn git_error(args: &[&str], stderr: &[u8]) -> io::Error {
    io::Error::other(format!(
        "git {} failed: {}",
        args.join(" "),
        String::from_utf8_lossy(stderr).trim()
    ))
}

fn git_command(repo: &Path) -> Command {
    let mut command = Command::new("git");
    command
        .current_dir(repo)
        .env_remove("GITHUB_TOKEN")
        .env_remove("GH_TOKEN");
    command
}

fn parse_github_origin(origin: &str) -> io::Result<(&str, &str)> {
    const PREFIXES: [&str; 6] = [
        "https://github.com/",
        "http://github.com/",
        "git@github.com:",
        "ssh://git@github.com/",
        "ssh://git@github.com:22/",
        "ssh://git@ssh.github.com:443/",
    ];
    let path = PREFIXES
        .iter()
        .find_map(|prefix| origin.trim().strip_prefix(prefix));
    let names = path.and_then(|path| {
        let path = path.strip_suffix('/').unwrap_or(path);
        path.strip_suffix(".git").unwrap_or(path).split_once('/')
    });
    let valid = |name: &str| {
        !name.is_empty()
            && name != "."
            && name != ".."
            && name
                .bytes()
                .all(|byte| byte.is_ascii_alphanumeric() || b"._-".contains(&byte))
    };
    names
        .filter(|(owner, repo)| valid(owner) && valid(repo))
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "Invalid GitHub origin URL"))
}

fn get_github_client() -> Result<Octocrab, Box<dyn Error>> {
    let token = std::env::var("GITHUB_TOKEN")
        .ok()
        .filter(|token| !token.trim().is_empty())
        .ok_or_else(|| io::Error::other("GITHUB_TOKEN environment variable is required"))?;
    rustls::crypto::ring::default_provider()
        .install_default()
        .map_err(|_| io::Error::other("Could not configure the HTTPS crypto provider"))?;
    let client = reqwest::Client::builder()
        .https_only(true)
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(30))
        .build()?;
    Ok(octocrab::OctocrabBuilder::new()
        .personal_token(token)
        .build_with_reqwest(client)?)
}
