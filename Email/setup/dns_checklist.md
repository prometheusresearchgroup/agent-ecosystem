# DNS Setup Checklist — Wiggleworm Email Server
# Updated: 2026-03-29
# Server: Hetzner VPX11 (dedicated email)

## Domains
1. wiggleworm.media
2. dengjen.com
3. timeledgertheory.com
4. prometheusresearch.tech

---

## Step 1: PTR Record (Hetzner — do this FIRST)

Hetzner Cloud Console → Networking → Primary IPs → Edit Reverse DNS

Set: `<VPS IP>` → `mail.wiggleworm.media`

This is instant on Hetzner (no support ticket needed).

---

## Step 2: A Record (one time, at wiggleworm.media registrar)

| Type | Name | Value | TTL |
|------|------|-------|-----|
| A | `mail` | `<VPS IP>` | 3600 |

This makes `mail.wiggleworm.media` point to the email server.

---

## Step 3: Per-Domain DNS Records

Repeat for EACH domain at its respective registrar:

### wiggleworm.media

| Type | Name | Value | TTL |
|------|------|-------|-----|
| MX | `@` | `mail.wiggleworm.media` (priority 10) | 3600 |
| TXT | `@` | `v=spf1 a mx ip4:<VPS_IP> ~all` | 3600 |
| TXT | `_dmarc` | `v=DMARC1; p=quarantine; rua=mailto:info@wiggleworm.media` | 3600 |
| TXT | `mail2026._domainkey` | `v=DKIM1; k=rsa; p=<KEY>` | 3600 |

### dengjen.com

| Type | Name | Value | TTL |
|------|------|-------|-----|
| MX | `@` | `mail.wiggleworm.media` (priority 10) | 3600 |
| TXT | `@` | `v=spf1 a mx ip4:<VPS_IP> ~all` | 3600 |
| TXT | `_dmarc` | `v=DMARC1; p=quarantine; rua=mailto:info@dengjen.com` | 3600 |
| TXT | `mail2026._domainkey` | `v=DKIM1; k=rsa; p=<KEY>` | 3600 |

### timeledgertheory.com

| Type | Name | Value | TTL |
|------|------|-------|-----|
| MX | `@` | `mail.wiggleworm.media` (priority 10) | 3600 |
| TXT | `@` | `v=spf1 a mx ip4:<VPS_IP> ~all` | 3600 |
| TXT | `_dmarc` | `v=DMARC1; p=quarantine; rua=mailto:info@timeledgertheory.com` | 3600 |
| TXT | `mail2026._domainkey` | `v=DKIM1; k=rsa; p=<KEY>` | 3600 |

### prometheusresearch.tech

| Type | Name | Value | TTL |
|------|------|-------|-----|
| MX | `@` | `mail.wiggleworm.media` (priority 10) | 3600 |
| TXT | `@` | `v=spf1 a mx ip4:<VPS_IP> ~all` | 3600 |
| TXT | `_dmarc` | `v=DMARC1; p=quarantine; rua=mailto:info@prometheusresearch.tech` | 3600 |
| TXT | `mail2026._domainkey` | `v=DKIM1; k=rsa; p=<KEY>` | 3600 |

**Note:** The DKIM public key (`<KEY>`) is printed by `install.sh` step 3. Each domain has its own key.

---

## Step 4: Verify DNS Propagation

```bash
# Run from any machine
for DOMAIN in wiggleworm.media dengjen.com timeledgertheory.com prometheusresearch.tech; do
    echo "=== $DOMAIN ==="
    dig MX $DOMAIN +short
    dig TXT $DOMAIN +short
    dig TXT _dmarc.$DOMAIN +short
    dig TXT mail2026._domainkey.$DOMAIN +short
    echo ""
done

# PTR
dig -x <VPS_IP> +short

# A record
dig A mail.wiggleworm.media +short
```

Or use: https://mxtoolbox.com/emailhealth

---

## Step 5: Test Delivery

1. Start Stalwart: `systemctl start stalwart-mail`
2. Send test: https://mail-tester.com
3. Target score: >= 9/10

---

## Mailbox Summary

| Domain | Account | Quota |
|--------|---------|-------|
| wiggleworm.media | info@ | 2 GB |
| wiggleworm.media | jonathan@ | 8 GB |
| prometheusresearch.tech | info@ | 2 GB |
| prometheusresearch.tech | jonathan@ | 8 GB |
| dengjen.com | info@ | 2 GB |
| timeledgertheory.com | info@ | 2 GB |

**Total: 6 accounts, 24 GB**

---

## Key Difference from Hostinger Setup

- Hetzner does NOT block port 25 (no support ticket needed)
- PTR record is self-service in Hetzner Cloud Console (instant)
- Both blockers that prevented Hostinger setup are eliminated
