# Pulo: the brief

**Goal.** One Mac window for everything that runs while agents write code: their workspaces, CI jobs, Kubernetes, and whatever else is on the machine. It should feel as considered as Linear and Vercel.

## Must have

| Said | The word | Done when |
| --- | --- | --- |
| "premium, like Linear and Vercel" | dark, dense product UI: hairline borders, one type family, little colour | it isn't mistaken for System Settings |
| "cool animations and transitions" | spring animation, stagger, shared-element selection, layout animation | every motion can be interrupted, none delays an action, Reduce Motion is obeyed |
| "ephemeral local CI/CD" | local workflow runs, one job per throwaway VM | `.github/workflows` run on this Mac with no GitHub account, and nothing from one job is there for the next |
| "ARM and x86" | arm64 VMs, with amd64 programs run through Rosetta for Linux | an amd64 image runs in a job |
| "work with Apple stuff, tests" | macOS VMs from a copy-on-write base | an Xcode test run finishes in a throwaway VM |
| "see the stats and logs" | live resource metrics, and one searchable log stream | what each workspace, service and app uses is visible, and its logs can be searched and followed |
| "set the resources that are allowed" | resource limits, checked before a start | Pulo never starts more than the person allowed, and says what to stop |
| "easy to use" | plain labels, one main action, details only when wanted | a new person finds state, logs, stats and the fix without a guide |
| "Kubernetes" | one shared single-node cluster, a namespace for each workspace | `kubectl` works against it |

## Avoid

Stock Mac look. Gradients, glow, glass, purple. Motion that decorates or makes someone wait. Connecting to a remote CI service. The iOS simulator: not wanted. State shown by colour alone.

## Limits we don't control

- Apple allows two macOS VMs at a time on one Mac.
- GitHub's own service can't be copied whole, so some workflows need changes to run here.

## Words

- **Workspace:** one agent's copy of a project, with its own code, databases and ports.
- **Job:** one run of a workflow's job on this Mac, in one VM that is then deleted.
- **Base:** the finished VM disk that each job's disk is cloned from.
