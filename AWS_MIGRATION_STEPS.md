# SmartHelpDesk AI — AWS Migration Steps (personal AWS account)

Companion to `DEPLOYMENT_GUIDE.md` (which documents the EC2 + Docker Hub
approach you validated before) and `DOCKER_DEPLOYMENT.md`. This version uses
**Amazon ECR** instead of Docker Hub, since you already have AWS credentials
ready and it keeps the image private with no extra sign-up. Same EC2 runtime
approach otherwise — the two guides can be cross-referenced.

## What was fixed in the repo before this guide

- `requirements.txt` was saved as UTF-16 (Windows editor artifact) — `pip
  install` would have failed to parse it. Re-saved as UTF-8.
- `Dockerfile` had `COPY .env.production /app/.env`, baking secrets straight
  into the image. Removed — secrets now go in only via `docker run -e` at
  runtime, never baked into the image, matching Section 5.2 of
  `DEPLOYMENT_GUIDE.md`. **You no longer need a `.env.production` file at
  all** — a local `.env` (from `.env.example`) is only for testing on your
  own machine.
- Added `.dockerignore` so `.env*`, `.git`, and local runtime data never
  land in the image.
- `Dockerfile` now runs `python -m spacy download en_core_web_sm` during
  build — without it, the Presidio PII redactor silently does nothing (it
  fails open and only logs the error).
- `ui/app.py` had a hardcoded `http://127.0.0.1:8000` backend URL (this is
  "Issue 9" in `DEPLOYMENT_GUIDE.md` — previously patched live with `sed`
  and never fixed in code). It now reads `API_URL` from an environment
  variable, matching the `-e API_URL=...` flag your own guide's `docker run`
  command already passes to the frontend container.
- `app/db/models.py`: `Ticket.created_at` default was the `datetime.datetime`
  class itself instead of `datetime.datetime.utcnow`. Fixed (was harmless
  today only because `ticket_service.py` always sets it explicitly).

Known but not fixed (call these out if you hit them):
- Only `test_smoke.py` has real tests; `test_hr_agent.py`, `test_it_agent.py`,
  `test_router.py`, `test_ticket_flow.py` are empty stubs.
- SQLite (`data/app.db`) and Chroma (`data/chroma`) live inside the
  container's filesystem. On a single EC2 instance that's fine as long as
  you don't remove the container without a volume. It will **not** survive
  if you later move to ECS Fargate (ARCHITECTURE.md's stated long-term
  target) — Fargate storage is ephemeral, so that move would need RDS/EFS
  first. Not today's problem, just flagging it for later.

---

## Phase 1 — Local prep (Windows)

1. Confirm Docker Desktop is running.
2. Install the AWS CLI v2 if you don't have it:
   https://awscli.amazonaws.com/AWSCLIV2.msi
3. Configure it with your new credentials:
   ```
   aws configure --profile smarthelpdesk
   ```
   Enter Access Key ID, Secret Access Key, the same region as
   `AWS_REGION` in `.env` (`us-east-2`), and output format `json`. Use an IAM
   user's key, never a root key. The user needs
   `AmazonEC2ContainerRegistryFullAccess`.
4. Create a local `.env` (used only for local testing, never baked into the
   image):
   ```
   copy .env.example .env
   ```
   Fill in `OPENAI_API_KEY=` and `AWS_ACCOUNT_ID=` (12 digits, no dashes).
   Leave `TICKET_BACKEND=db`. Never put AWS access keys in this file.

## Phase 2 — Build and test the image locally

```powershell
cd C:\Users\tvasu\Projects\smarthelpdesk-ai

docker build -t smarthelpdesk-copilot .

docker run -d --name smarthelpdesk -p 8000:8000 --env-file .env smarthelpdesk-copilot

docker run -d --name smarthelpdesk-ui -p 8501:8501 --link smarthelpdesk `
  -e API_URL=http://smarthelpdesk:8000 `
  smarthelpdesk-copilot `
  streamlit run ui/app.py --server.port 8501 --server.address 0.0.0.0
```

Verify:
- Backend: http://localhost:8000/health → `{"status":"ok",...}`
- Frontend: http://localhost:8501 → ask a question, confirm you get an
  answer (not "Backend error").

If it works locally, clean up before pushing:
```powershell
docker rm -f smarthelpdesk smarthelpdesk-ui
```

## Phase 3 — Push the image to Amazon ECR

AWS settings come from `.env`. First confirm you are on the right account,
then build and push:

```powershell
.\scripts\deploy.ps1 -CheckOnly
.\scripts\deploy.ps1
```

The script stops if the CLI profile does not match `AWS_ACCOUNT_ID`, and
creates the ECR repository the first time. If Windows blocks it, run
`powershell -ExecutionPolicy Bypass -File scripts\deploy.ps1`.

(If you'd rather use Docker Hub exactly as in `DEPLOYMENT_GUIDE.md` Section
2, that still works fine now that no secrets are baked into the image —
just skip this phase and follow that section instead.)

## Phase 4 — Launch the EC2 instance

1. **IAM → Roles → Create role** (AWS service → EC2), named `EC2-SSM-Role`:
   - `AmazonSSMManagedInstanceCore` (browser terminal)
   - `AmazonEC2ContainerRegistryReadOnly` (pull the image)
2. **EC2 → Launch instance**
   - Name: `smarthelpdesk-ai`
   - Region: the same as `AWS_REGION` in `.env`
   - AMI: Amazon Linux 2023, 64-bit (x86)
   - Instance type: `m7i-flex.large` (8GB) or `c7i-flex.large` (4GB) if marked
     free tier eligible, otherwise `t2.medium` (4GB). `t2.micro` is too small.
   - Key pair: proceed without one (Session Manager is used instead)
   - Inbound rules: HTTP 80 and HTTPS 443 from anywhere. Nothing else: the
     app's own ports (8000 and 8501) stay private.
   - Storage: 30GB gp3
   - Advanced details → IAM instance profile: `EC2-SSM-Role`
   - Advanced details → User data:
     ```
     #!/bin/bash
     dnf install -y docker
     systemctl enable --now docker
     ```
3. **EC2 → Elastic IPs**: allocate one and associate it with the instance.
4. **DNS**: point the domain's `A` record at the Elastic IP.

## Phase 5 — Connect and deploy

Connect with **EC2 → Connect → Session Manager**. The commands below run there.

Save the app settings. The key is typed at a prompt, so it is not kept in the
shell history:

```bash
sudo bash -c 'read -rsp "OpenAI key: " K; umask 077; printf "OPENAI_API_KEY=%s\nMODEL_NAME=gpt-4o-mini\nCHROMA_PERSIST_DIR=data/chroma\nTICKET_BACKEND=db\nAPP_ENV=production\nADMIN_USERNAMES=\n" "$K" > /root/smarthelpdesk.env; echo; echo saved'
```

Set these in every new session (same values as your local `.env`):

```bash
export AWS_REGION=us-east-2
export AWS_ACCOUNT_ID=your-12-digit-account-id
export REGISTRY="$AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com"
export IMAGE="$REGISTRY/smarthelpdesk-copilot:latest"
export DOMAIN=smarthelpdesk.keertana-nandyala.com
```

Download and start the app:

```bash
aws ecr get-login-password --region "$AWS_REGION" | sudo docker login --username AWS --password-stdin "$REGISTRY"
sudo docker pull "$IMAGE"
sudo docker network create shd

sudo docker run -d --name smarthelpdesk --restart always --network shd \
  -v shd-data:/app/data --env-file /root/smarthelpdesk.env "$IMAGE"

sudo docker run -d --name smarthelpdesk-ui --restart always --network shd \
  -e API_URL=http://smarthelpdesk:8000 "$IMAGE" \
  streamlit run ui/app.py --server.port 8501 --server.address 0.0.0.0

sudo docker run -d --name caddy --restart always --network shd \
  -p 80:80 -p 443:443 -v caddy-data:/data caddy:2 \
  caddy reverse-proxy --from "$DOMAIN" --to smarthelpdesk-ui:8501
```

- Tickets, accounts and the knowledge base live in the `shd-data` volume, so
  they survive replacing the container. Because the volume covers all of
  `/app/data`, knowledge base files changed in a newer image do not replace
  the ones already in it.
- The database tables are created automatically at startup.
- Caddy gets and renews the HTTPS certificate itself. This works only once the
  domain points at this server and ports 80 and 443 are open.

### Deploying a new version

Run `.\scripts\deploy.ps1` on your computer. Then on the server, set the
variables above, log in and pull again, remove the two app containers with
`sudo docker rm -f smarthelpdesk smarthelpdesk-ui`, and repeat their two
`docker run` commands. Leave `caddy` and the volumes alone.

### Admin access

`/admin` pages are limited to usernames in `ADMIN_USERNAMES`
(comma-separated); nobody is an admin when it is empty. **Register the account
in the app first**, because sign-up is open and anyone could claim an unused
name. Then edit `/root/smarthelpdesk.env` and recreate the `smarthelpdesk`
container (a restart does not reload the file).

## Phase 6 — Verify

```bash
sudo docker ps
sudo docker exec smarthelpdesk python -c "import urllib.request as u; print(u.urlopen('http://localhost:8000/health').read())"
```

Then open `https://smarthelpdesk.keertana-nandyala.com`, sign up, ask a
question and create a ticket. If HTTPS fails, check `sudo docker logs caddy`.

`DEPLOYMENT_GUIDE.md` Part 2 covers problems from the earlier deployment.
