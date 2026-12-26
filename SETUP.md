# Repo setup checklist

Settings only the owner can click, in GitHub, for bitswype/steady_profiles.

## Branch protection for main

Settings, Branches, Add rule, pattern `main`:

- [ ] Require a pull request before merging
- [ ] Require approvals: 1 (CODEOWNERS review required)
- [ ] Dismiss stale approvals when new commits are pushed
- [ ] Require status checks to pass: the `validate` job
- [ ] Require branches to be up to date before merging
- [ ] Require conversation resolution before merging
- [ ] Do not allow bypassing the above settings (or allow only yourself,
      knowingly)
- [ ] Block force pushes and deletions (default with protection)

## Repository settings

- [ ] Settings, Actions, General: workflow permissions read-only
- [ ] Fork pull request workflows: require approval for first-time contributors
- [ ] Issues on, Discussions optional, Wiki off, Projects off
- [ ] No secrets in the repo. CI needs none. The app holds no token, ever.

## Why this is enough

Profiles are data in a closed vocabulary. CI rejects serials, URLs, unknown
quirks, bad opcodes, and out-of-range values before a human looks. A human
still merges everything. The app revalidates on device, requires the published hash, and treats
downloaded profiles as display only in this version.

## Pushing this scaffold

Aoife could not reach GitHub over SSH from her machine (connection reset by
the network proxy), so this tree was scaffolded locally with the remote set.

```
cd steady_profiles
git remote -v
git push -u origin main
```

If the GitHub repo was created with a README or license, either push to an
empty repo or reconcile once:

```
git pull origin main --allow-unrelated-histories
```

Then do the branch protection checklist above, and profile number one is live.
