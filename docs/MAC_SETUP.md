# Run Phase 1 on an Apple Silicon MacBook Air

Use your Mac's Terminal and browser. You do not need UTM, an Ubuntu ISO, `apt`,
Homebrew, or a separate Python/Node/PostgreSQL installation. The application
still runs in isolated Linux containers, using ARM64 natively on your Mac's
processor. Phase 1 uses sample invoices and a fake email provider.

This compatibility update preserves SteerArco's workflow and protections.
See [executed checks and platform limits](APPLE_SILICON_HANDOFF.md). Linux ARM
checks and a physical Mac/Docker Desktop check are recorded separately.

## 1. Install and open Docker Desktop

Download **Docker Desktop for Mac with Apple silicon** from
[Docker's official Mac installation page](https://docs.docker.com/desktop/setup/install/mac-install/).
Move Docker to Applications, open it, finish its setup, and wait for the engine
to show that it is running. Use the normal ARM Linux VM; there is no need to
enable Intel/Rosetta emulation. Stop the old UTM VM to free your Mac's memory.

Start with Docker Desktop's default memory setting. If a build exits with code
137 or an out-of-memory message, close other heavy apps and inspect Docker's
Resources settings. The first build downloads several images and packages, so
keep Internet access available and allow several minutes.

Open **Terminal** on the Mac and check:

```bash
git --version
docker version
docker compose version
```

If Git prompts to install Apple's Command Line Tools, accept and finish that
installation. `xcode-select --install` opens the same installer. If Terminal
cannot find Docker, finish Docker Desktop's CLI tools setup and open a new
Terminal window. `docker version` should show both Client and Server.

## 2. Get the correct branch

For a new download, from a folder such as your home directory:

```bash
git clone --branch codex/steerarco-phase-1-checkpoint https://github.com/Amanuel-jissa/steerarco.git
cd steerarco
```

The repository is private; use your existing GitHub authentication or GitHub
Desktop if Git asks you to sign in. Your GitHub account password is not a Git
HTTPS password. Do not put access tokens in commands or send them in chat.

If you already have a checkout **on your Mac**, open Terminal in that folder:

```bash
git status --short --branch
git fetch origin
git switch codex/steerarco-phase-1-checkpoint
git pull --ff-only origin codex/steerarco-phase-1-checkpoint
```

If Git reports local edits or a conflict, preserve them and resolve that state
before proceeding; do not reset or delete the checkout. A checkout inside the
old Ubuntu VM is separate from your Mac's filesystem. `main` does not contain
the completed Phase 1 application; use the branch above.

## 3. Start SteerArco

```bash
./scripts/dev-up.sh
```

On your Apple Silicon Mac, the first line should say:

```text
Starting SteerArco using native linux/arm64 containers.
```

The script selects Docker Desktop's context, builds the pinned application,
creates local credentials, initializes PostgreSQL, and starts the same Phase 1
services. Do not use `sudo`. A successful startup prints the local UI address.
You can close the Terminal afterward; keep Docker Desktop running.

## 4. Open and sign in

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in Safari or Chrome on your
Mac. The page title is **Invoice workbench**, with **FAKE PROVIDER ONLY** shown.

From the `steerarco` folder, copy your local operator key to the Mac clipboard:

```bash
pbcopy < .runtime/operator-bootstrap
```

Select **Tenant A**, paste into **Operator bootstrap key**, and click
**Sign in as human**. This locally generated key is not your GitHub password.
Keep it private. The `.local` and `.runtime` folders are ignored by Git.

## 5. Run the first invoice demonstration

1. In **Task & limits**, keep **Accept and return receipt** and
   **Qualified fake replay** selected.
2. Click **Create task draft**, inspect the scope, then **Confirm task scope**.
3. Click **Prepare fixed route**.
4. Open **Exact review**, inspect all destinations, message text and the PDF.
   The browser verifies the attachment and request bytes before enabling approval.
5. Check the review acknowledgement and click **Approve exact message**.
6. Return to **Task & limits**, click **Dispatch approved message**, wait a few
   seconds, and click **Refresh state**.

Expect provider acceptance `SUCCEEDED`, one send spent and none held. **History**
shows the committed events. `Delivery: unobserved` is expected: this is simulated
provider acceptance, not delivery of a real email. No provider/API key is needed.
The execution route is inspectable structured text; a visual graph editor is
later-phase work. See [UI.md](UI.md) for recovery and lost-response demonstrations.

## Stop and resume

```bash
./scripts/dev-down.sh
./scripts/dev-up.sh
```

Run the first command to stop and the second when ready to resume. Normal shutdown
keeps your data volumes. Retain `.local` with those volumes: its credentials and
the saved database belong together. `--volumes` is a destructive reset, not a
normal shutdown option.

## Troubleshooting

- **Docker is not ready:** open Docker Desktop and wait. Inspect `docker context
  show`; it normally selects `desktop-linux`. If it points elsewhere, choose
  Docker Desktop using `docker context use desktop-linux`. Remove stale
  `DOCKER_HOST`/`DOCKER_CONTEXT` overrides from this Terminal if you previously
  set them for another environment.
- **It selects amd64 on an Apple Silicon Mac:** inspect the selected Docker
  server/context. The launcher follows the server, not an emulation preference.
  A conflicting `STEERARCO_PLATFORM` fails with an explanation; unset that variable.
- **Port 8000 is occupied:** run `STEERARCO_PORT=18000 ./scripts/dev-up.sh`, then
  visit `http://127.0.0.1:18000`.
- **Mount denied:** keep the checkout in a Mac folder shared with Docker Desktop,
  such as your home directory, or grant that folder in Docker Desktop settings.
- **Certificate error:** corporate networks may need a combined PEM CA bundle;
  set `STEERARCO_CA_BUNDLE` to it. TLS verification must stay enabled.
- **A service failed:** inspect the commands below. `init-db` and `renderer`
  showing `Exited (0)` is normal; they complete one-time setup. A restarting
  janitor is a startup failure that needs its log, not a reason to disable seccomp.

```bash
./scripts/dev-compose.sh ps -a
./scripts/dev-compose.sh logs --tail=80
```

Share the specific error text if you need help. Do not share `.local` contents,
the operator bootstrap key, or raw browser session traces.
