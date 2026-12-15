# Oracle Cloud "Always Free" VM Deployment Guide

Host **Aaradhya BI System** on an always-on Oracle Cloud VM with permanent local SSD persistence (`/var/data`), zero hibernation, and automatic HTTPS via Caddy.

---

## 1. Create the Oracle Cloud Always Free VM
1. Sign in to [Oracle Cloud](https://cloud.oracle.com/) (choose **India West (Mumbai)** or **India South (Hyderabad)** as your home region for lowest latency).
2. Go to **Compute → Instances → Create Instance**:
   - **Image:** `Canonical Ubuntu 24.04` (or `22.04`).
   - **Shape:** `VM.Standard.A1.Flex` (**Always Free**, e.g. `2 OCPU`, `12 GB RAM`) or `VM.Standard.E2.1.Micro` (**Always Free**, `1 OCPU`, `1 GB RAM`).
   - **Networking:** Assign a **Public IPv4 address**.
   - **Boot Volume:** `50 GB`–`100 GB` (Always Free includes up to 200 GB total).
   - **SSH Keys:** Download or paste your SSH public key.

## 2. Open Ports 80 & 443 in Oracle VCN
1. On the Instance details page, click your **Subnet** → **Security Lists** → **Default Security List**.
2. Add two **Ingress Rules**:
   - **Source CIDR:** `0.0.0.0/0`, **IP Protocol:** `TCP`, **Destination Port Range:** `80`
   - **Source CIDR:** `0.0.0.0/0`, **IP Protocol:** `TCP`, **Destination Port Range:** `443`

## 3. Deploy on the VM
SSH into your VM and run:

```bash
git clone https://github.com/hiranmaya84/aaradhya_bi_system.git
cd aaradhya_bi_system
bash deploy/oracle/setup_oracle_vm.sh
```

The script automatically:
- Installs Docker & Docker Compose
- Opens ports `80` and `443` in Ubuntu's `iptables`/`ufw`
- Configures automatic Let's Encrypt **HTTPS** using `<PUBLIC-IP>.sslip.io` (or pass your own domain via `AARADHYA_DOMAIN=bi.yourdomain.com bash deploy/oracle/setup_oracle_vm.sh`)
- Starts `aaradhya-bi` with a persistent Docker volume (`aaradhya_data` mounted at `/var/data`)

## 4. Connect the Android App
1. Open **Aaradhya Field** on Android → select **Live Server**.
2. Enter the HTTPS URL printed at the end of the setup script (e.g. `https://<VM-PUBLIC-IP>.sslip.io` or `https://bi.yourdomain.com`).
3. Tap **Test Connection** and **Sign In**.

## Updating Later
```bash
cd ~/aaradhya_bi_system
git pull origin main
cd deploy/oracle
sudo docker compose up -d --build
```
Your SQLite database and snapshots in the `aaradhya_data` volume are preserved across rebuilds and reboots.
