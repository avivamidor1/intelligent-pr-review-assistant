# Project context: generic defaults

Used when a repository provides nothing to describe itself: no `.avivops/context.md`, no
instruction file for AI assistants, no contributing guide and no README. These are
general review conventions, not this project's own, so a finding that relies on one is a
general expectation, not a project rule. To give reviews the project's real conventions
and core paths, add `.avivops/context.md` to the repository's default branch.

No core paths are defined, so no file is treated as core.

## Security

- Input from clients (headers, cookies, paths, query strings, request bodies) and from
  files or other services is untrusted until validated.
- Secrets and credentials never belong in code, configuration committed to the
  repository, logs or error messages.
- Authentication and authorization checks are not bypassable, and fail closed.
- Queries, shell commands, file paths and templates built from input are a common
  injection risk; look for parameterisation and escaping.

## Correctness and error handling

- Edge cases (empty, missing, zero, negative, very large, concurrent) are handled.
- Errors are neither swallowed nor turned into misleading results; resources are released
  on every path.
- A change of behaviour is visible in the PR's description, tests or docs.

## Concurrency and state

- State shared across requests, threads, processes or instances needs a clear owner and
  synchronisation, and doesn't grow without bound.
- Per-process state is not shared when the code runs as several workers or replicas.

## Public API and compatibility

- Public names, signatures, defaults, configuration keys, file formats and wire formats
  are compatibility promises: changing or removing one is a breaking change.
- New dependencies, and dependency upgrades, change what gets installed and run.

## Tests and documentation

- New behaviour and fixed bugs come with tests that exercise them.
- User-facing changes come with updated documentation.
