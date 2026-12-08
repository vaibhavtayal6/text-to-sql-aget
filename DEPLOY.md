# Deploying Querent for $0 on an Oracle Cloud "Always Free" server

One small Linux server runs the same `docker-compose.yml` you use locally, plus
[Caddy](https://caddyserver.com) in front for free, automatic HTTPS:

```
internet ──:443 HTTPS──> caddy ──> frontend :3000 ──/api/*──> backend :8000
                           ▲                                      │
            querent.duckdns.org (free name)            /data volume: accounts, chats, datasets
```

**Why one server and not a mix of free hosting services?** Querent keeps its data
in SQLite files, streams answers for up to 3 minutes, and loads datasets into pandas.
Most free tiers wipe the disk on restart, cut long requests, or give you 512 MB
of RAM. A real VM has none of those limits, and Oracle's free one is large
(up to 4 ARM cores, 24 GB RAM, 200 GB disk).

What this repo provides for it:

| File | What it does |
|---|---|
| `docker-compose.prod.yml` | Layered on top of `docker-compose.yml`: adds Caddy, hides the frontend's port, turns on HTTPS-only cookies, real client IPs for rate limits, demo limits, log rotation |
| `deploy/Caddyfile` | HTTPS certificate + reverse proxy + security headers |
| `.env.example` | Server settings: your domain and e-mail |
| `deploy/backup.sh` | Consistent nightly backup of `/data` |

Allow about an hour the first time. Steps 1 to 4 happen in web consoles, 5 to 9 on the server.

---

## 0. Push your code

The server gets the code with `git clone`, so everything must be committed and pushed
first (including new files such as `frontend/app/icon.svg`). If the GitHub repo is
private, the server will need a [personal access token](https://github.com/settings/tokens)
(read-only, "Contents") to clone it.

## 1. Create the Oracle Cloud account

1. Sign up at <https://www.oracle.com/cloud/free/>.
2. **Home region:** choose carefully, it cannot be changed later, and free ARM servers
   exist only there. A less popular region is more likely to have free capacity.
3. A credit card is asked for to verify identity. You are not charged while you only use
   resources labelled **"Always Free-eligible"**.
4. Optional safety net: *Billing & Cost Management → Budgets → Create budget* of $1 with an
   e-mail alert, so any accidental paid resource is noticed at once.

## 2. Create the server

*Compute → Instances → Create instance*:

| Setting | Value | Why |
|---|---|---|
| Image | **Canonical Ubuntu 24.04** (the aarch64 one) | Docker images for Python and Node exist for ARM |
| Shape | **Ampere → VM.Standard.A1.Flex**, 2 OCPU, 12 GB RAM | Half the free allowance; leaves room for a second server later. Use 4 / 24 GB if you want to run Ollama |
| Networking | Create a new VCN with a **public subnet**, assign a public IPv4 | So the internet can reach it |
| SSH keys | Upload your public key (`~/.ssh/id_ed25519.pub`) or download the generated one | The only way to log in |
| Boot volume | Default (~47 GB) is plenty | The free allowance is 200 GB in total |

**"Out of capacity"?** Free ARM capacity is shared. Try another availability domain, try
again later, or temporarily pick 1 OCPU / 6 GB.

Note the **public IP address** shown on the instance page.

## 3. Open ports 80 and 443 in Oracle's firewall

Oracle blocks everything except SSH by default.
*Instance page → Subnet → Security list → Add ingress rules*, source `0.0.0.0/0`:

- TCP, destination port **80** (Let's Encrypt checks it, then Caddy redirects to HTTPS)
- TCP, destination port **443** (HTTPS)
- UDP, destination port **443** (HTTP/3, optional)

## 4. Get a free domain name

1. Sign in at <https://www.duckdns.org>, create a subdomain, e.g. `querent`.
2. Set its IP to the server's public IP and save.
3. Check from your laptop: `dig +short querent.duckdns.org` should print that IP.

The IP of an Oracle instance stays the same as long as the instance exists, so this is a
one-time step.

## 5. Prepare the server

```bash
ssh ubuntu@<public-ip>

# security updates (Ubuntu also installs them automatically afterwards)
sudo apt update && sudo apt -y upgrade

# Oracle's Ubuntu image has its own firewall (iptables) that rejects new connections:
# allow web traffic and make the rule survive reboots
sudo iptables -I INPUT -p tcp -m multiport --dports 80,443 -j ACCEPT
sudo iptables -I INPUT -p udp --dport 443 -j ACCEPT
sudo netfilter-persistent save

# Docker + Compose, from Docker's official script
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu
exit          # log out and back in so the docker group applies
```

## 6. Configure and start Querent

```bash
ssh ubuntu@<public-ip>
git clone https://github.com/<you>/<repo>.git querent
cd querent

# the app's secrets
cp backend/.env.example backend/.env
nano backend/.env          # set GEMINI_API_KEY (free at https://aistudio.google.com/apikey)

# the server's settings
cp .env.example .env
nano .env                  # set DOMAIN and ACME_EMAIL

# a short name for the two-file compose command (add it to ~/.bashrc to keep it)
alias dc='docker compose -f docker-compose.yml -f docker-compose.prod.yml'

dc up -d --build           # the first build takes a few minutes on ARM
dc logs -f caddy           # wait for "certificate obtained successfully", then Ctrl+C
```

## 7. Check it works

- Open `https://<your-domain>`: the landing page with a padlock in the address bar.
- `curl https://<your-domain>/api/health` answers with JSON.
- Try the demo as a guest, ask a question, and watch the steps stream in.
- **Real client IPs:** `dc logs backend | tail` should show *your* IP, not `172.x.x.x`.
  If it shows 172.x, every visitor would share one rate-limit bucket.
- `dc ps` shows only caddy publishing ports (80, 443); frontend and backend show none.

## 8. Backups

```bash
./deploy/backup.sh         # writes backups/querent-<date>.tar.gz, keeps 14 days
crontab -e                 # then add this line for every night at 03:15:
15 3 * * * cd /home/ubuntu/querent && ./deploy/backup.sh >> backups/backup.log 2>&1
```

A backup on the same server does not survive losing the server. Copy one off it from time
to time (`scp ubuntu@<ip>:querent/backups/<file> .`), or sync the folder to Oracle Object
Storage, which is free up to 20 GB, with [rclone](https://rclone.org/oracleobjectstorage/).

**Restore:** stop the backend (`dc stop backend`), unpack the archive into the volume
(`docker run --rm -v querent_t2s-data:/data -v $PWD/backups:/b alpine tar xzf /b/<file> -C /data`),
then `dc start backend`. The volume name starts with the folder name; check it with `docker volume ls`.

## 9. Monitoring

Create a free [UptimeRobot](https://uptimerobot.com) HTTP monitor for
`https://<your-domain>/api/health` every 5 minutes. It e-mails you when the site goes down.

## Updating

```bash
cd ~/querent && git pull && dc up -d --build && docker image prune -f
```

The data in the `/data` volume and the certificates in `caddy-data` are kept.

---

## Optional: run the LLM on the server with Ollama

With 4 OCPU / 24 GB you can show the "fully local" mode. It runs on CPU only, so answers take
noticeably longer than with Gemini; a small model such as `qwen2.5-coder:3b` keeps it usable.

```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen2.5-coder:3b
# let the backend container reach it (port 11434 stays closed to the internet by step 3)
sudo systemctl edit ollama     # add:  [Service]  Environment="OLLAMA_HOST=0.0.0.0"
sudo systemctl restart ollama
```

Set `OLLAMA_MODEL=qwen2.5-coder:3b` in `backend/.env`, then `dc up -d`.

## Things to know

- **Idle servers can be reclaimed.** Oracle may stop an Always Free instance whose CPU,
  network and memory all stay very low for 7 days. Upgrading the account to "Pay As You Go"
  removes this, still at $0 as long as you only create Always Free resources (this is what the
  $1 budget alert in step 1 is for).
- **Gemini's free tier** allows Google to use prompts to improve its products. Tell visitors
  not to upload sensitive data.
- **Certificate not issued?** Almost always DNS (step 4) or a closed port (steps 3 and 5).
  Caddy retries on its own; `dc logs caddy` says why.
- **502 errors:** `dc ps` and `dc logs backend`. The backend must pass its health check before
  the frontend starts.
