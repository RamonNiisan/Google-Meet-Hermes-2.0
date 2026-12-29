# Contributing — Google-Meet-Hermes 2.0

Thanks for considering a contribution. This is an independent distribution derived from the Nous Research Hermes Agent Google Meet plugin. Keep the upstream MIT license and attribution in `LICENSE` and `NOTICE.md`; do not imply endorsement by Google, OpenAI, or Nous Research.

## Before opening a change

1. Check the issue/discussion first for overlapping work. Do not include real meeting transcripts, personal data, OAuth tokens, cookies, profile directories, or host-specific secrets in an issue, test, commit, or screenshot.
2. Keep claims aligned with evidence. Describe untested operating systems, providers, versions, and end-to-end behavior as unverified. Do not claim that consent, identity, permissions, or disclosure risks are fully solved.
3. Keep installation and runtime files private to the active Hermes home. Do not add credentials or generated meeting artifacts to this repository.
4. For changes to external behavior, review `references/ARCHITECTURE.md`, `SECURITY.md`, and the relevant README section. Separate private meeting-room evidence from public release documentation.

## Local checks

Use an isolated development profile and a test room only when participants have agreed. The commands below validate the working tree without publishing or deploying it:

```bash
python3 -m pytest -q tests
hermes plugins validate . --json
```

Run tests from the repository root using the Python environment with the declared project dependencies and the Hermes version you intend to support. `hermes plugins validate` imports plugin code; run it only on source you trust. A passing local suite does not establish compatibility with every Hermes release, operating system, browser, Google account, provider, or live meeting. Do not test against a live meeting without explicit agreement from all participants.

## Pull requests

Explain the user-visible change, affected platforms and dependencies, verification actually performed, and any known limitations. Keep security-sensitive changes reviewable and focused. Never include secrets in the patch. Maintainers may ask for additional tests or decline claims that cannot be reproduced.

## Distribution

No contribution is published, deployed, or merged merely by running local checks. A release requires maintainer review, verification of the intended public repository and revision, and a separate explicit release action.
