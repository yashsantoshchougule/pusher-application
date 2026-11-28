# PUS-08 — Traffic, journey, and history controls omit reference states and labels

[Master](MASTER.md).

Add preset-specific VU caps using the live limits already returned with the staged profile, along with duration and breaker preset labels. Add accessibly labeled mode quick filters for history and prepare clones within the current host's limits before staging. Use the existing stored run metadata and retain the current verified destination for a cloned draft.

Show the staged API Builder mode, add step order controls, and allow an operator to clear old metadata requirements. Reject enabled journeys with zero steps at the save boundary and disable the draft launch when incomplete. Reuse the current runtime-only input scrubbing and Guard gates. Verify reordered step metadata and validation through the loopback workflow. Confirm clone limits and the preset calculation in the existing frontend unit suite.
