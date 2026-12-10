---- MODULE ReleasePush ----
EXTENDS Naturals

CONSTANTS MaxAdvances, MaxAttempts
VARIABLES remote, snapshot, attempts, phase, pushed, publish
vars == <<remote, snapshot, attempts, phase, pushed, publish>>

Init ==
    /\ remote = 0
    /\ snapshot = 0
    /\ attempts = 0
    /\ phase = "plan"
    /\ pushed = FALSE
    /\ publish = FALSE

AdvanceBranch ==
    /\ phase \in {"plan", "push", "refresh"}
    /\ remote < MaxAdvances
    /\ remote' = remote + 1
    /\ UNCHANGED <<snapshot, attempts, phase, pushed, publish>>

PlanRelease ==
    /\ phase = "plan"
    /\ snapshot' = remote
    /\ phase' = "push"
    /\ UNCHANGED <<remote, attempts, pushed, publish>>

PushAtomically ==
    /\ phase = "push"
    /\ snapshot = remote
    /\ attempts' = attempts + 1
    /\ pushed' = TRUE
    /\ phase' = "confirmed"
    /\ UNCHANGED <<remote, snapshot, publish>>

RejectStalePush ==
    /\ phase = "push"
    /\ snapshot < remote
    /\ attempts' = attempts + 1
    /\ phase' = IF attempts' < MaxAttempts THEN "refresh" ELSE "failed"
    /\ UNCHANGED <<remote, snapshot, pushed, publish>>

Refresh == phase = "refresh" /\ phase' = "plan"
           /\ UNCHANGED <<remote, snapshot, attempts, pushed, publish>>

EmitTag == phase = "confirmed" /\ phase' = "done" /\ publish' = TRUE
           /\ UNCHANGED <<remote, snapshot, attempts, pushed>>

Done == phase \in {"done", "failed"} /\ UNCHANGED vars

Next == AdvanceBranch \/ PlanRelease \/ PushAtomically \/ RejectStalePush
        \/ Refresh \/ EmitTag \/ Done

NoStrandedRelease == phase # "failed"
PublishRequiresPush == publish => pushed
====
