import Lean

-- Each true entry is an attempt rejected because the branch advanced.
def releaseStranded : Nat → List Bool → Bool
  | 0, _ => true
  | _ + 1, [] => false
  | n + 1, true :: rest => releaseStranded n rest
  | _ + 1, false :: _ => false

theorem oneAttemptStrandsAfterOneRejection :
    releaseStranded 1 [true] = true := by decide

/-- With more attempts than stale rejections, a pending release is not stranded. -/
theorem retryBudgetCoversBranchAdvances (attempts : Nat) (stale : List Bool)
    (bound : (stale.filter id).length < attempts) :
    releaseStranded attempts stale = false := by
  induction stale generalizing attempts with
  | nil =>
    cases attempts <;> simp_all [releaseStranded]
  | cons rejected rest ih =>
    cases attempts with
    | zero => simp at bound
    | succ remaining =>
      cases rejected with
      | false => rfl
      | true =>
        simp [releaseStranded]
        apply ih
        simpa using bound

#print axioms retryBudgetCoversBranchAdvances
