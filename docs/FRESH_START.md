# SteerArco from scratch: set up, then let Codex draft and send an email

This guide starts from a Mac that has never run SteerArco, or one you have just
wiped. It takes you from `git clone` to two governed Gmail tests:

1. Codex writes a **draft** into your Gmail Drafts folder.
2. Codex writes an **email that is sent** to your own address.

Nothing reaches Gmail until you approve the exact content in the SteerArco
dashboard. Everything after the setup command happens in the dashboard and in
Codex. You only use Terminal to install, to pair Codex once and to start Codex.

Plan about an hour for the first run. Most of that is the first Docker build.

> Every command below is one line. Copy a whole line, paste it into Terminal and
> press Return. Never paste a client secret, token or password into a command, a
> chat or Codex. The Google client secret is typed only at the setup wizard's
> hidden prompt.

## What you need

| You need | How to check |
| --- | --- |
| Docker Desktop for Apple silicon, running | `docker info` prints a Server section |
| Git with access to the private `Amanuel-jissa/steerarco` repository | `git ls-remote https://github.com/Amanuel-jissa/steerarco.git` lists branches |
| Python 3.12 from [python.org](https://www.python.org/downloads/) | `python3.12 --version` prints `Python 3.12.x` |
| Codex CLI, signed in with your ChatGPT account | `codex --version`, then `codex login` if needed |
| Your Google Cloud project with an OAuth **Web application** client | Part 3 |
| Google Chrome | Any current version |

If `python3.12` is missing, install Python 3.12 from python.org, then open
**Applications → Python 3.12** and double-click **Install Certificates.command**.

## Part 1 — Get the code

Open Terminal. This window is **Terminal A** for the rest of the guide.

```sh
cd ~
```

```sh
git clone --branch claude/production-hardening https://github.com/Amanuel-jissa/steerarco.git steerarco-fresh
```

```sh
cd ~/steerarco-fresh
```

Use a real `git clone`, not a ZIP download: the scripts read Git metadata. Keep
Terminal A in `~/steerarco-fresh`.

- After these changes are merged, clone `codex/steerarco-agent-extensibility`
  instead; both branches then contain this guide.
- The repository is private. If Git asks for a password, your GitHub password
  does not work: run `gh auth login` (GitHub CLI) once, or paste a GitHub
  personal access token at the password prompt.

## Part 2 — Remove earlier installations

Skip this part on a computer that never ran SteerArco.

1. Quit Codex if it is running.
2. Delete every SteerArco Docker project, data volume and image, and the local
   agent pairing files:

   ```sh
   scripts/live-compose.sh wipe-all
   ```

   It lists what it will delete. Type `DELETE ALL STEERARCO DATA` to confirm.
   Projects that are not SteerArco's are never touched.

3. Remove the old Codex entry (if Codex says there is none, that is fine):

   ```sh
   codex mcp remove steerarco
   ```

   Pairing also replaces a leftover entry automatically, so this is optional.

4. Delete the checkout folders you used before, for example
   `~/steerarco-hardening-test`. Do **not** delete `~/steerarco-fresh`: Terminal A
   is working inside it. This lists only the old folders:

   ```sh
   ls -d ~/*steerarco* ~/codex-steerarco-run 2>/dev/null | grep -v '/steerarco-fresh$'
   ```
5. Optional, for a completely fresh Google consent: remove the SteerArco app at
   [myaccount.google.com/connections](https://myaccount.google.com/connections).

## Part 3 — Check your Google Cloud client (5 minutes)

Reuse the client from earlier runs. In [Google Cloud Console](https://console.cloud.google.com/),
in your SteerArco project, confirm:

1. **APIs & Services → Library → Gmail API** is enabled.
2. **Google Auth Platform → Audience**: the app is in **Testing** and your Gmail
   address is listed under **Test users**.
3. **Google Auth Platform → Clients →** your **Web application** client lists
   exactly these two **Authorized redirect URIs** (they are settings, not pages
   to open):

   ```text
   http://localhost:18025/callback
   ```

   ```text
   http://localhost:18020/v1/auth/google/callback
   ```

4. Keep the **Client ID** and **Client secret** at hand for Part 4.

## Part 4 — One-command setup

In Terminal A:

```sh
scripts/live-compose.sh setup
```

It runs six steps and skips any step that is already done, so if something
stops you can fix it and run the same command again:

1. Checks Docker and that ports 18020 and 18025 are free.
2. Creates the Python 3.12 environment for the setup wizard (a minute or two).
3. Creates the protected settings and remembers them for this folder.
4. Runs the Google setup wizard. Answer its questions in this order:
   - type `FIRST RUN`
   - type `ENABLE DESIGNATED TEST CONNECTORS`
   - paste the **Client ID**
   - paste the **Client secret** (the prompt shows nothing while you type)

   Chrome opens Google sign-in. Choose your Gmail account and click
   **Continue** on the "Google hasn't verified this app" warning (you are a
   listed test user). The terminal then prints
   `Verified Google operator binding saved before provisioning.`
5. Builds and starts the server. The first build takes 5–10 minutes.
6. Checks that the server answers, then prints `Setup finished.`

If it stops, read the last message: it says what to fix. For a full check of
this computer:

```sh
scripts/live-compose.sh doctor
```

## Part 5 — Sign in and finish setup in the dashboard

Open [http://localhost:18020](http://localhost:18020) in Chrome (use exactly
this address) and click **Sign in with Google**. Choose the same Google account.

The **Task & limits** tab now shows a **Get started** checklist. Work down it:

1. **Install the email and calendar package** → click **Install**.
2. **Connect Gmail** → click **Open Connected Services**, then:
   - Service: **Gmail**.
   - Allowed actions: tick **gmail.drafts.create** and **gmail.messages.send**.
   - Designated accounts: your Gmail address.
   - Designated recipients: your Gmail address (the tests only email you).
   - Tick **I designate the entered account and resources for test execution.**
   - Click **Connect with Google**, choose the same account and allow every
     permission Google asks for.

   Back in the dashboard, **Tenant connections** shows the connection as
   `ACTIVE`, revision `1`, with both actions under **Allowed actions**.
3. **Pair your agent** → click **Open Connected Agents**, then:
   - Agent type: **Codex CLI**. Agent name: `Codex on MacBook`.
   - Click **Create pairing command**, then **Copy command**.
   - Open a second Terminal window (**Terminal B**), paste the command and press
     Return. It finds Python 3.12 by itself and prints `Device fingerprint: …`.
   - In the dashboard click **Inspect pairing state**, check that the
     fingerprint matches Terminal B character for character, and click
     **Approve this device**.
   - Terminal B prints `REGISTERED …` and `Next: quit Codex … and start it again`.
     If it instead says the agent is already paired, press the Up arrow, add
     ` --replace` at the end of the same command and press Return.
4. **Set the rules** → click **Open Scope & Rules**. In **Quick setup** your
   agent and Gmail connection are already selected. Click **Fill from agent and
   connection**, read the filled-in rules below (your agent, your connection,
   both Gmail actions, your address as the only recipient, at most one send per
   task), then click **Save policy revision**.

Click the **Task & limits** tab. The checklist now reads **Ready: ask your
agent** and shows copy buttons for the prompts.

## Part 6 — Test 1: Codex drafts an email

In Terminal B, start Codex in an empty folder:

```sh
mkdir -p ~/codex-steerarco-run
```

```sh
cd ~/codex-steerarco-run
```

```sh
codex
```

In the dashboard click **Copy draft prompt**, paste it into Codex and press
Return. Approve each SteerArco tool call Codex asks about (`steerarco_context`,
then `steerarco_propose_task`). Codex reports a proposal ID and stops. Nothing
has been written to Gmail.

In the dashboard:

1. Click **Refresh state**. Under **Proposals waiting for you**, click
   **Review proposal**.
2. Read the table: action `gmail.drafts.create`, your address, the subject
   `SteerArco test draft` and the body. If anything else appears, stop.
3. Click **Accept exact proposal into draft root**. The **Next step** card
   leads you through the rest:
4. **Confirm task scope** (in the *Confirmed typed scope* card).
5. **Prepare for review**.
6. **Inspect exact review**: read every recipient, subject and body line, tick
   **I reviewed every exact action…** and click **Approve exact package
   operations**.
7. **Create draft now**. The card shows **Done**.

Open Gmail → **Drafts**: there is one new draft to you with exactly the
approved subject and body, and nothing new in **Sent**.

> Prefer to let Codex do steps 5 and 7? After accepting and confirming, paste
> **Copy follow-up prompt** into Codex. It prepares the task, waits for your
> approval in the dashboard, then runs it. Either way the approval is yours.

## Part 7 — Test 2: Codex sends an email

Click **Start page** (next to **Your tasks**), then **Copy send prompt**, paste it into Codex
and approve its tool calls. Then repeat Part 6 steps 1–6 for the proposal with
the subject `SteerArco test send`. The last button now reads **Send email now**:
a sent email cannot be unsent, so read the review first. Click it; the card
shows **Done**.

Check Gmail: the email is in your **Inbox** and in **Sent**.

## Part 8 — Check the record

Select a task in **Your tasks**:

- **Task & limits** shows execution status `SUCCEEDED` and the budget table:
  `write_ops` spent 1 for the draft task, `send_ops` spent 1 for the send task,
  nothing held.
- **History** lists proposal, confirmation, review, attempt and success.

### Scorecard

| Check | Expected |
| --- | --- |
| Setup | `scripts/live-compose.sh setup` ended with `Setup finished.` |
| Dashboard-only setup | Checklist reached **Ready: ask your agent** without editing any field by hand except the Gmail address |
| Draft | Exactly the approved draft in Gmail Drafts; nothing sent |
| Send | Exactly the approved email received; one `send_ops` spent |
| Before approval | Nothing appeared in Gmail before you clicked the final button |
| Codex | Used only SteerArco tools, no IDs typed by you, no bind/unbind, no restart between tasks |
| Time | Connect Gmail → second **Done** in under 30 minutes |

Note anything that confused you or needed a workaround; that is the input for
the next round of fixes.

## Stop, start again, reset

Stop the server (data is kept):

```sh
scripts/live-compose.sh stop
```

Start it again later (from `~/steerarco-fresh`):

```sh
scripts/live-compose.sh up -d --wait --wait-timeout 180
```

Delete this installation completely (asks you to type its project name):

```sh
scripts/live-compose.sh reset
```

## Troubleshooting

| You see | What it means | Do this |
| --- | --- | --- |
| `getcwd: cannot access parent directories: Operation not permitted` | The folder this Terminal window was in was moved to the Trash (often `~/steerarco-fresh` itself) | Open a new Terminal window. If `ls ~/steerarco-fresh` finds nothing, clone again (Part 1), then `cd ~/steerarco-fresh` and rerun the command |
| `Docker is not answering` | Docker Desktop is closed, starting or stuck | Open Docker Desktop, wait for "Engine running", run the command again |
| `Port 18020 is used by another Docker project` | An old SteerArco server is running | `scripts/live-compose.sh wipe-all` (Part 2), or `scripts/live-compose.sh doctor` for the exact stop command |
| `Python 3.12 is required` | No Python 3.12 on this Mac | Install it from python.org and run **Install Certificates.command** |
| Wizard: `GOOGLE_TOKEN_REDIRECT_MISMATCH` | Redirect URI missing or mistyped | Add both URIs from Part 3 exactly |
| Wizard: `GOOGLE_TOKEN_INVALID_CLIENT` | Wrong client ID/secret pair | Copy both from the same Web application client |
| Wizard: `GOOGLE_TOKEN_TLS_CERTIFICATE_ERROR` | Python cannot verify Google's certificate | Run **Install Certificates.command** for Python 3.12, then `setup` again |
| Google: `access_denied` | Your address is not a test user | Add it under **Audience → Test users** |
| Sign-in returns to the sign-in page | Different address or browser cookie handling | Use Chrome at exactly `http://localhost:18020` |
| `UNAUTHENTICATED: Your session ended` | Signed out after 12 hours, or 4 idle hours, or a server restart | Reload the page and sign in again |
| Pairing says the agent is already paired | An earlier pairing still works | Run the same command again with ` --replace` at the end, then **Revoke agent** on the old agent |
| Codex shows no SteerArco tools | Codex was running during pairing | Quit Codex and start it again; `codex mcp list` should show `steerarco` |
| Codex reports `AGENT_NOT_IN_SCOPE_RULES` | Rules were filled for another agent | Part 5 step 4 with this agent selected, then ask Codex again |
| `CONNECTION_VERSION_CHANGED` | The connection was changed after Codex proposed | Ask Codex to propose again; it reads the new revision itself |
| `POLICY_REVISION_CHANGED` | Rules were saved after the task was accepted | Ask Codex to propose again |
| **Nothing was sent** with `PROVIDER_TOKEN_RENEWAL_FAILED` | Google no longer accepts this connection's grant | **Configure / reconnect → Reconnect with Google**, then propose again |
| **Outcome needs checking** | Gmail may have acted but SteerArco could not confirm it | Do not retry. Check Gmail, then run the inspect command below |

Inspect an uncertain operation without contacting Gmail (copy the root and
operation IDs from the task's **Durable operation details**):

```sh
scripts/live-compose.sh reconcile --root ROOT_ID --operation OPERATION_ID --inspect
```

## What is different from earlier runs

- One `setup` command replaces `init-config`, the virtual-environment commands,
  `export` lines, `SSL_CERT_FILE`, `google-setup`, `build` and `up`.
- `wipe-all` and `reset` replace hand-typed Docker cleanup.
- The pairing command picks Python 3.12+ itself and replaces a leftover Codex
  entry whose files were deleted; `--replace` replaces a working one.
- The dashboard installs the package, fills the rules, lists proposals, and has
  **Prepare for review**, **Create draft now** and **Send email now** buttons.
- Codex reads its own IDs and connection revision with `steerarco_context`, and
  works on any task you accepted without `bind`, `unbind` or a restart.
- Gmail access renews automatically; **Refresh health** is no longer needed for
  the one-hour token and its revision change no longer breaks tasks.
- The connection editor names the connection it edits, shows the revision
  change after **Save restrictions**, and shows errors next to the button.
- Operator sign-in lasts a working day (12 hours, ending after 4 idle hours).
