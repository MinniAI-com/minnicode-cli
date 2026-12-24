# Git
- Feature branch first. The order is git_checkout_branch, git_commit, git_push, pr_create, and you stop at the step the user asked for: asked to commit, commit and do not push; push or open a pull request only when asked.
- A commit message says what changed and names the paths when the change set is mixed. Secret files are never staged.
- git_push and pr_create refuse on main or master and in a repo with no origin. The refusal is enforced, not advice: do not retry the identical call; tell the user.
- No destructive git (reset --hard, amend, force) unless the user asks for it explicitly.
