# Security model

The **tailnet is the security boundary**: a device that can reach this host over
Tailscale can use the model and, with `--with-vanta`, VantaMCPd. The LAN cannot.

- **Listeners.** Traefik listens on port 8000 of this host's Tailscale address
  (`GLM_TAILSCALE_IP` in `gateway/gateway.env`) and of `127.0.0.1`. Every other
  model, gateway and Vanta port binds loopback. LAN connections to port 8000 are
  refused, because nothing listens there. SSH (port 22) is not changed.
- **Allowlist.** Every route, including `/health`, admits only `100.64.0.0/10` and
  `127.0.0.1`; other sources get 403. This also covers containers on Docker bridge
  networks.
- **Keys stay on the server.** For `/v1` and `/direct/v1`, Traefik's `forwardAuth` asks
  the key injector for the model key; for `/mcp`, for the Vanta token. Traefik then
  sets that `Authorization` header and replaces any value from the client. The
  router, llama-server and VantaMCPd still check their keys, so their loopback ports
  answer only requests carrying the key files' contents. The key injector rechecks the
  client address that Traefik reports and never logs keys. The archive tap runs before
  the injection, so archived requests never contain a key.
- **Encryption.** Tailscale encrypts traffic between devices (WireGuard); the HTTP
  inside the tunnel is plain.
- **Who has access.** Every device and user on the tailnet that Tailscale ACLs allow to
  reach this host on port 8000, and every user with a shell on the server (through
  `127.0.0.1:8000`). On a shared tailnet, restrict port 8000 with
  [Tailscale ACLs](https://tailscale.com/kb/1018/acls), especially with Vanta, whose
  tools have root access to the enrolled nodes.
- **Monitoring.** Grafana at `/grafana/` is read-only for these clients; editing needs
  its admin login. Its dashboards show service, SSH and kernel logs and Vanta's commands,
  but no chat content. Prometheus, Loki, Alloy and the exporters listen on loopback only.
- **Firewall.** If ufw is active, setup allows TCP 8000 on `tailscale0` (tagged
  `glm53`) and removes the LAN-range rules of earlier versions. Inactive ufw is left
  unchanged; the listen addresses alone keep the LAN out.
- **Boot.** `glm53-gateway` starts after `tailscaled` and waits up to 2 minutes for the
  Tailscale address. If the address is still missing, Docker restarts Traefik until it
  can bind. If the host's Tailscale address changes (for example after re-adding the
  node), rerun `./setup.sh --dir <install directory>` and restart `glm53-gateway`.
- **IPv6.** Only the Tailscale IPv4 address is served. Clients resolving the MagicDNS
  name to its IPv6 address fall back to IPv4 after a refused connection.
- **Without Tailscale.** From a machine without Tailscale, tunnel over SSH:
  `ssh -N -L 8000:127.0.0.1:8000 <ssh-host>`, then use `http://127.0.0.1:8000/v1`.
