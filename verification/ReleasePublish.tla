---- MODULE ReleasePublish ----
\* Publication of the release archives by .github/workflows/publish-release.yml.
\* A run builds every target, may check and attest the archives, uploads them to
\* a draft release, and makes the release public. A run can fail after any step;
\* a rerun starts from the build again and reuses the existing draft.
EXTENDS Naturals

CONSTANTS
    Targets,        \* release targets
    MacTargets,     \* targets packaged with macOS tar
    NoCopyfile,     \* packaging sets COPYFILE_DISABLE=1
    CheckArchives,  \* the release checks every archive before publishing
    MaxRuns         \* runs, including reruns after a failure

ASSUME MacTargets \subseteq Targets

VARIABLES runs, phase, built, release, assets, attested
vars == <<runs, phase, built, release, assets, attested>>

\* "bad" is an archive with an extra AppleDouble member, which install.sh rejects.
Archive == {"none", "good", "bad"}

Init ==
    /\ runs = 1
    /\ phase = "build"
    /\ built = [t \in Targets |-> "none"]
    /\ release = "none"
    /\ assets = [t \in Targets |-> "none"]
    /\ attested = [t \in Targets |-> "none"]

Build(t) ==
    /\ phase = "build"
    /\ built[t] = "none"
    /\ \E result \in (IF t \in MacTargets /\ ~NoCopyfile THEN {"good", "bad"} ELSE {"good"}):
           built' = [built EXCEPT ![t] = result]
    /\ UNCHANGED <<runs, phase, release, assets, attested>>

BuildDone ==
    /\ phase = "build"
    /\ \A t \in Targets : built[t] # "none"
    /\ phase' = IF CheckArchives THEN "check" ELSE "attest"
    /\ UNCHANGED <<runs, built, release, assets, attested>>

\* scripts/release.py check-archives fails the run on any archive install.sh would refuse.
Check ==
    /\ phase = "check"
    /\ phase' = IF \A t \in Targets : built[t] = "good" THEN "attest" ELSE "failed"
    /\ UNCHANGED <<runs, built, release, assets, attested>>

\* The attestation covers the archive bytes that this run built.
Attest ==
    /\ phase = "attest"
    /\ attested' = built
    /\ phase' = "upload"
    /\ UNCHANGED <<runs, built, release, assets>>

\* gh release create --draft, or reuse the draft left by an earlier run.
\* gh release upload --clobber may stop after any subset of the archives.
Upload ==
    /\ phase = "upload"
    /\ release # "published"
    /\ release' = "draft"
    /\ \E uploaded \in SUBSET Targets:
           /\ assets' = [t \in Targets |-> IF t \in uploaded THEN built[t] ELSE assets[t]]
           /\ phase' = IF uploaded = Targets THEN "publish" ELSE "failed"
    /\ UNCHANGED <<runs, built, attested>>

Publish ==
    /\ phase = "publish"
    /\ release' = "published"
    /\ phase' = "done"
    /\ UNCHANGED <<runs, built, assets, attested>>

\* Publish release from workflow_dispatch with the same tag.
Rerun ==
    /\ phase = "failed"
    /\ runs < MaxRuns
    /\ runs' = runs + 1
    /\ phase' = "build"
    /\ built' = [t \in Targets |-> "none"]
    /\ UNCHANGED <<release, assets, attested>>

Stop == phase \in {"done", "failed"} /\ UNCHANGED vars

Next ==
    \/ \E t \in Targets : Build(t)
    \/ BuildDone \/ Check \/ Attest \/ Upload \/ Publish \/ Rerun \/ Stop

Spec == Init /\ [][Next]_vars

TypeOK ==
    /\ built \in [Targets -> Archive]
    /\ assets \in [Targets -> Archive]
    /\ attested \in [Targets -> Archive]
    /\ release \in {"none", "draft", "published"}

\* Every public archive installs on its platform.
PublishedReleaseInstalls ==
    release = "published" => \A t \in Targets : assets[t] = "good"

\* Every public archive has a provenance attestation for its exact bytes.
PublishedAssetsAttested ==
    release = "published" => \A t \in Targets : assets[t] = attested[t]
====
