Installing a Manamon 1 server on a Linux VPS (Debian or Ubuntu)
===============================================================

1. Copy manamon1-server.tar.gz and setup_manamon_server.sh to the VPS, for example:
       scp manamon1-server.tar.gz setup_manamon_server.sh root@your-server:
2. On the VPS, as root:
       bash setup_manamon_server.sh 9589 9590
   9589 is the port players use, 9590 is the control port for the Manamon Server Manager.
3. At the end it prints the control key. Keep it secret: it lets someone start, stop and change
   your server.
4. In the Manamon Server Manager: Host tab > A remote server (VPS) > address, control port 9590,
   control key > Connect to the remote server. Start, Stop, Restart and Save settings now act on
   the VPS.
5. In the game, add the server (File menu > Online servers > Add a server) and create the first
   account: it becomes the owner.

If your VPS provider has its own firewall, allow TCP ports 9589 and 9590 there too.
Running the setup again updates the server and keeps your settings and accounts.
