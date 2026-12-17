# 0002: A shared base image with agent CLIs, and prebuilt images for remote runs

- **Created:** 2026-12-17
- **Related:** [0000](0000-initial-setup.md) ("Environment", "Network"), [0001](0001-scrub-arm.md) ("Git history")

## Summary

Every task image starts with a shared base, defined once in
`src/simuser_prbench/images.py` and `templates/base/`, independent of any
spec. The workspace base holds the system packages, `tea`, Node and three
agent CLIs at pinned versions: Codex, Claude Code and opencode. Harbor skips
its per-trial agent install when the agent's `--version` command already
succeeds, so a trial no longer downloads Node and the agent each time. The
base is byte-identical in every task of every spec, so Docker builds it once
per machine, and only the task-specific layers differ.

The scrubbed forge image no longer has the original-to-alias map in any
layer: the map is bind-mounted for the build step that uses it, as the
workspace image already does.

The doc also sets out the next step, which is not built: build each task's
images once, push them to a private registry, and point the tasks at them.
Remote backends such as Modal can then start trials from pulled images
instead of building them per trial.

## Context and problem

A trial has four phases. Measured locally on the five sklearn-16705 tasks
with Codex (jobs `2026-12-16__22-50-24` and `2026-12-17__10-45-08`):

| Phase | Time per trial |
| --- | --- |
| Environment setup (compose build + start) | 8–11 s (Docker's build cache) |
| Agent setup (Harbor installs Codex) | 55–172 s |
| Agent run | 18–35 s |
| Verifier | 8–9 s |

Agent setup dominated. Harbor installs installed agents at runtime, inside the
started container: system packages, nvm, Node 22, then the agent from npm.
None of it is cached, and the time depends on download speed and on how many
trials install at once.

Remote backends make both setup phases worse. Our environment has two
containers (the workspace and the Gitea forge), and Harbor runs a compose
environment on Modal as Docker-in-Docker: each trial gets a sandbox with its
own `dockerd` and runs `docker compose build` with no layer cache. Every trial
would then build the workspace (shallow fetch of the repository), seed the
forge, and install the agent. With hundreds of tasks and several samples per
task, that cost repeats thousands of times.

Terminal-bench avoids the build cost by pinning a prebuilt image per task
(`docker_image = "alexgshaw/build-cython-ext:20251031"` in terminal-bench-2),
which Harbor pulls instead of building. It does not avoid the agent install:
its images do not ship agents.

Separately, the scrubbed forge image held the original-to-alias map. Its
Dockerfile copied the forge seed, including `scrub-build/config.json`, into
a layer, and `build_forge.sh` deleted it in a later layer. A deleted file is
still in the earlier layer. Locally this does not matter, because the agent
cannot see the forge image. A pushed image would let anyone who pulls it undo
the scrubbing.

## Goals

- No per-trial agent install for the agents we run: Codex, Claude Code,
  opencode.
- One home for everything a task image needs regardless of the RFC, shared
  by every task of every spec.
- No secret or scrub map in any image layer, so images can be pushed later.
- A design for prebuilt images that later work can implement without changing
  the task contract again.

## Non-goals

- Choosing or running a registry, and running on Modal. Both wait for a
  private registry.
- Baking every agent Harbor supports. Others still install per trial, as before.
- Collapsing the forge into the workspace container (see Alternatives).

## Proposed design

### The shared base (built)

`images.py` holds the pinned inputs (base images, `tea`, Node, the agent
CLIs) and renders `templates/base/workspace.Dockerfile.j2` and
`templates/base/forge.Dockerfile.j2` from those constants only. A task input
in a base template is an undefined-variable error, so the base cannot depend
on a spec. Each task's Dockerfiles open with the matching base, verbatim,
between the markers `# ---- shared base ... ----` and
`# ---- task-specific ----`. After it come the task-specific layers: the
checkout, git config and `USER agent` in the workspace; the seed and
`build_forge.sh` in the forge.

Rendering the base into each task keeps every task buildable on its own,
with no registry. Docker's layer cache turns identical instructions into
shared layers. When a registry exists, the base becomes one published image
and the task Dockerfiles start `FROM` it (see below).

What belongs in the base: anything an agent or the forge needs regardless of
the RFC. What does not: anything derived from a spec, a thread or a
participant.

### Agent CLIs in the workspace base (built)

The workspace base has, in order:

1. The system packages (git, curl, jq, sqlite3, python3, less), plus
   `ripgrep`, `procps` and `xz-utils`. Codex and Claude Code need the first
   two; Harbor installs them when they are missing.
2. `tea` and its wrapper.
3. Node `22.24.0` from the official tarball, checked against a pinned SHA-256
   for `amd64` and `arm64`, unpacked into `/usr/local`.
4. `npm install -g` of the pinned CLIs, then `codex --version`,
   `claude --version` and `opencode --version` as a build-time check.
5. `ENV DISABLE_AUTOUPDATER=1`. The agent phase has no internet, so Claude
   Code's self-update could only fail.
6. The `agent` user, `/app` and `/workspace`.

Versions live in `images.py` (`NODE_VERSION`, `NODE_SHA256`,
`AGENT_PACKAGES`):

| CLI | npm package | Version |
| --- | --- | --- |
| Codex | `@openai/codex` | 0.178.0 |
| Claude Code | `@anthropic-ai/claude-code` | 2.1.352 |
| opencode | `opencode-ai` | 1.19.6 |

All three install into `/usr/local/bin`, which is on the `agent` user's
`PATH`. Harbor's install for each agent starts with
`is_requested_version_installed`, which runs the agent's version command.
With no `--ak version=...`, any installed version counts and is recorded as
the trial's agent version. With a different requested version, Harbor
installs that version as before, so pinning never blocks a run.

### Scrub map out of the forge image (built)

`taskgen` writes the scrub inputs to `environment/forge/scrub-build/`, outside
the `seed/` folder the Dockerfile copies. In the scrub arm, the forge
Dockerfile runs `build_forge.sh` with
`RUN --mount=type=bind,source=scrub-build,target=/tmp/scrub-build`, and the
script reads the map from there. No layer of the forge image contains it.

### Prebuilt images in a registry (designed, not built)

1. **Tags from content.** Each image's tag is a hash of the files it is built
   from: the workspace build context without `docker-compose.yaml`, and the
   forge context. The same inputs give the same tag, so rebuilding tasks from
   `data/raw` stays byte-identical, and a task's tag changes exactly when its
   image would.
2. **The task points at its images.** With a registry configured, `build`
   writes `docker_image = "<registry>/<task>:<tag>"` in `task.toml`, and gives
   the forge service `image: <registry>/<task>-forge:<tag>` with no `build:`.
   Harbor's Docker-in-Docker path always runs `docker compose build`, so a
   forge service that still had `build:` would be rebuilt in every trial. The
   Dockerfiles stay in the task so the images can be rebuilt; `--force-build`
   builds the workspace locally, as in terminal-bench.
3. **A push command.** A new command builds and pushes the base images once,
   then each task's images (`linux/amd64`, plus `linux/arm64` for local
   runs), skipping tags the registry already has. Task Dockerfiles then start
   `FROM` the published base instead of repeating it, so every task's image
   shares the base layers by digest, not only by cache.
4. **A private registry.** Public images get crawled, which would defeat both
   the training-data canary and the scrubbing.

Without a registry configured, `build` writes the tasks it writes today.

## Alternatives considered

- **Do nothing.** One to three minutes of agent install per trial locally,
  and full image builds per trial on Modal.
- **Let Harbor install agents, but cache downloads.** Harbor installs into a
  fresh container, so there is nothing to cache across trials without changing
  Harbor.
- **A separate base image that tasks build `FROM` now.** It would share the
  base by digest, but a task could not build until someone had built or
  pulled the base, and there is no registry to pull from. Rendering the base
  into each task keeps tasks self-contained. The switch to `FROM` comes with
  the registry.
- **Pinned versions in `taskgen.py`.** That module is the per-task builder.
  The base is shared by every spec, so its inputs live in their own module.
- **Node from Ubuntu's packages.** Ubuntu 24.04 ships Node 18, older than the
  Node 22 Harbor installs for these agents, and not pinned to a version.
- **Fold the forge into the workspace container.** One image would let Modal
  use its own image cache without Docker-in-Docker, which starts faster. But
  the agent would share a container with Gitea's files and process, which
  changes what it can reach. That needs its own decision.

## Evaluation and validation

- Unit tests: in every task of both variants, the workspace and forge
  Dockerfiles contain the matching base verbatim, with nothing before it but
  comments. The base pins every CLI and both Node checksums, and names no
  repository. In the scrub arm, the forge map is outside `seed/` and is
  bind-mounted.
- Layer probe: the images for two participants at different cutoff commits,
  and one from the scrubbed variant, share their first 7 filesystem layers
  (the Ubuntu image and the six base steps). Only later layers differ.
- Docker probe: the workspace image builds (83 s from a cold cache on an
  arm64 Mac). As `agent`, it reports `codex-cli 0.178.0`,
  `2.1.352 (Claude Code)`, `1.19.6`, Node `v22.24.0` and ripgrep 14.1.0, with
  `DISABLE_AUTOUPDATER=1`.
- Leak probe: every layer of the saved scrubbed forge image (11 layers) has
  no `scrub-build` or `scrub_git` file and no occurrence of a real handle.
- Oracle: 5/5 on `tasks/` and 5/5 on the scrubbed variant.
- Codex (GPT-6 Luna) on `tasks/`: agent setup took 0 s on every trial (it
  took 55–172 s before), and Harbor recorded Codex 0.178.0, the baked
  version. The agent scored 3/5. The Codex run used the same agent
  layers before they moved into `templates/base/`.
- Oracle on the final layout (shared base): 5/5 on `tasks/` and 5/5 on the
  scrubbed variant. Rebuilds are byte-identical.
- Not tested on `linux/amd64` hardware or on Modal.

## Reproducibility

Node is pinned by version and SHA-256. The agent CLIs are pinned by version,
but their npm dependencies are resolved at image build, so two builds at
different times can differ below the top level. A pushed image, pinned by
digest, is the reproducible artifact once the registry exists. The generated
tasks stay byte-identical across rebuilds.

## Risks and mitigations

- **Stale agents.** Pinned CLIs fall behind. Bumping `AGENT_PACKAGES` in `images.py` is a
  one-line change and a task version bump. A run can also request another
  version (`--ak version=...`), and Harbor installs it per trial.
- **A version check that fails silently.** If Harbor's version command for an
  agent stops matching how we install it, Harbor falls back to installing per
  trial. That is slow but still correct. Agent-setup time in job results
  shows it.
- **The agent can see other agents' CLIs.** Each image now has three agent
  CLIs, whichever agent runs. The CLIs hold no credentials and the agent phase
  has no internet, so they give no new reach.
- **Image size.** The agent layers add roughly 500 MB to the workspace image.
  They are shared, so they are stored once per machine or registry.

## Rollout and migration

Task version 0.7.0, a major change, because the agent's environment gains Node
and the three CLIs. The scrub map move changes only how the scrubbed forge is
built. Rebuild variants in `datasets/` with `build --scrub -o
datasets/scrubbed` and similar. Results from earlier versions remain
comparable for the vote, but not for setup times.

## Open questions

- Which private registry (GHCR, ECR, Docker Hub private)? Harbor's Modal
  backend pulls the main image with registry credentials. Whether it can
  authenticate pulls inside the Docker-in-Docker sandbox for the forge image
  is TBD.
- Should CLI versions follow upstream releases on a schedule, or only when a
  run needs a newer one?
- Is the forge worth folding into the workspace container on Modal, given the
  isolation it gives up?
