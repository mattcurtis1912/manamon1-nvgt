Installing a Manamon 1 server on a Linux VPS (Debian or Ubuntu)
===============================================================

1. Copy manamon1-server.tar.gz, setup_manamon_server.sh and setup_manamon_tls.sh to the VPS:
       scp manamon1-server.tar.gz setup_manamon_server.sh setup_manamon_tls.sh root@your-server:
2. On the VPS, as root:
       bash setup_manamon_server.sh 9589 9590
   9589 is the port players use, 9590 is the control port for the Manamon Server Manager.
3. At the end it prints the control key. Keep it secret: it lets someone start, stop and change
   your server.
4. Turn on encryption (strongly recommended). Point a domain name at the VPS first, then:
       bash setup_manamon_tls.sh manamon.example.com
   This gets a free Let's Encrypt certificate (renewed automatically) and switches the server and
   the control service to encrypted connections. Port 80 must be free for a moment; if another web
   server already uses port 80, give the folder it serves for /.well-known/acme-challenge/ as a
   second argument (AzuraCast: /var/lib/docker/volumes/azuracast_acme/_data/challenges).
   Without encryption, players are warned before connecting and passwords could be read on the way.
5. In the Manamon Server Manager: Host tab > A remote server (VPS) > address, control port 9590,
   control key > Connect to the remote server. Start, Stop, Restart and Save settings now act on
   the VPS.
6. In the game, add the server (File menu > Online servers > Add a server) and create the first
   account: it becomes the owner.

If your VPS provider has its own firewall, allow TCP ports 9589 and 9590 there too.
Running the setup again updates the server and keeps your settings and accounts.
