# Webhook fixtures

Hand-built from the payload shapes in GitHub's webhook documentation (`pull_request`, `ping`,
`installation`, `installation_repositories`), trimmed to the fields AvivOps reads plus a few
realistic neighbours. They are **not** recorded deliveries: the GitHub App doesn't exist yet
(M3.1). M4 captures real deliveries through smee.io and replaces or extends these.

Conventions: the repository owner is account `101` (`avivops-test`), the sender `202`
(`contributor`), installation `55501`, PR `#7` at head `6dcb09b5…`. Tests sign the bodies
with the test secret, and vary single fields with `copy.deepcopy` for edge cases.
