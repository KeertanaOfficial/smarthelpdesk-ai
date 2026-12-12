# Switching to a different AWS account

Follow these steps in order. They were used for the move on 2026-12-12.
Longer commands are in [AWS_MIGRATION_STEPS.md](AWS_MIGRATION_STEPS.md).

Never put access keys in `.env`, in the code, or in a chat.

**What changes:** four settings in `.env`, one DNS record, and new AWS
resources. No app code changes.

## Before you start

- [ ] Leave the old server and old key alone until the new site works.
- [ ] Decide whether you need the old tickets and user accounts. They are in
      the `shd-data` Docker volume on the old server and **do not move by
      themselves**. These steps do not cover copying them, so work that out
      before the old account closes.
- [ ] Make sure you can sign in to Namecheap, which manages the domain's DNS.
- [ ] Start Docker Desktop. Turn any VPN off: it can break the upload, and it
      changes your IP address.

## 1. Create a key in the new account

1. Sign in to the new account and note its 12-digit ID (menu, top right).
   Turn on MFA for the root user.
2. **IAM → Users → Create user**: `smarthelpdesk-cli`, no console access,
   policy `AmazonEC2ContainerRegistryFullAccess`.
3. Open the user → **Security credentials → Create access key → CLI**.

Do not create a key for the root user.

## 2. Save the key on your computer

Use a **new profile name**, so the old account's key is not overwritten:

```powershell
aws configure --profile smarthelpdesk-new
```

Enter the key, the secret, the region (`us-east-2`) and `json`. No message at
the end is normal.

## 3. Update `.env`

```
AWS_PROFILE=smarthelpdesk-new
AWS_REGION=us-east-2
AWS_ACCOUNT_ID=<new 12-digit ID, no dashes>
ECR_REPOSITORY=smarthelpdesk-copilot
```

Check it. It must say `OK` with the new account ID:

```powershell
.\scripts\deploy.ps1 -CheckOnly
```

## 4. Upload the app

```powershell
.\scripts\deploy.ps1
```

The first upload is about 4 GB and can take half an hour or more. Keep the
computer awake. If it is interrupted, run it again; finished parts are kept.

## 5. Create the server

Follow **Phase 4** of [AWS_MIGRATION_STEPS.md](AWS_MIGRATION_STEPS.md): the
`EC2-SSM-Role` role, the server, and an Elastic IP. Easy to miss:

- [ ] Right region selected at the top of the page
- [ ] **Proceed without key pair** chosen in the popup, then **Launch instance**.
      Wait for the green Success message.
- [ ] Storage 30 GB
- [ ] **IAM instance profile** set to `EC2-SSM-Role`
- [ ] Ports 80 and 443 open to anywhere, and no other ports

## 6. Point the domain at the new server

Namecheap → **Domain List → Manage → Advanced DNS** → change the
`smarthelpdesk` A record to the new Elastic IP → click the **green check
mark**. Leave the other records alone; they run the main website.

## 7. Start the app

Follow **Phase 5** of [AWS_MIGRATION_STEPS.md](AWS_MIGRATION_STEPS.md) in
**Connect → Session Manager**. Have your OpenAI key ready.

Start `caddy` last, after the DNS change and with ports 80 and 443 open.

## 8. Check it

- [ ] `sudo docker ps` shows `smarthelpdesk`, `smarthelpdesk-ui` and `caddy` as `Up`
- [ ] https://smarthelpdesk.keertana-nandyala.com loads
- [ ] You can sign up, ask a question and create a ticket

## 9. Set spending limits

- **OpenAI:** Billing → turn **Auto recharge** off and keep a small balance.
  This is what limits the cost, because anyone can sign up on the site.
- **AWS:** Billing → Budgets → monthly cost budget with email alerts. Exclude
  **Credits**, or costs can show as $0. A budget warns you; it does not stop
  the server.

## 10. Clean up

- [ ] Put the new Elastic IP in `README.md`
- [ ] In the old account, once you need nothing from it: terminate the server,
      release the Elastic IP, delete the ECR repository and delete the access
      key. Terminating deletes the old data for good.
- [ ] Remove the old profile from `~/.aws/credentials` and `~/.aws/config`

## If something goes wrong

| Problem | Likely cause and fix |
|---|---|
| `config profile could not be found` | The key was not saved. Repeat step 2 with the exact profile name from `.env`. |
| Script says the profile is a different account | `.env` and the key do not match. Fix whichever is wrong. |
| Upload stops with `closed network connection` | The connection dropped, often a VPN. Run the script again. |
| No server in the list | The launch was not finished, or another region is selected. |
| Session Manager's **Connect** is grey | The role is missing. **Actions → Security → Modify IAM role**, reboot, wait 5 minutes. |
| Site does not load anywhere | Check the DNS record, ports 80 and 443, then `sudo docker logs caddy`. |
| Site loads on mobile data but not at home | The router still has the old address. Wait 30 minutes or restart it, then run `ipconfig /flushdns`. |
| No HTTPS certificate | DNS was changed after `caddy` started. Run `sudo docker restart caddy`. |
