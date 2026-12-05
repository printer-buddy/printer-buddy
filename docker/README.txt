docker/
Dockerfile - builds the image
docker-compose.yml - builds and runs it
entrypoint.sh - first-start setup (settings, box ID, remote access, AI model), then Printer Buddy

Start (from the printer-buddy folder)
docker compose -f docker/docker-compose.yml up -d --build

Build choices (put in front of the command)
PB_CHANNEL=stable (default) or nightly
PB_AI=off (default), lite, basic or heavy (heavy runs on the CPU)

Settings (in docker-compose.yml under environment)
PORT=8081 - another port
PB_REMOTE=on - share links that work from anywhere; off removes the tunnel
SCAN_SUBNETS=192.168.1.0/24 - the network to scan for printers

Your printers, settings, box ID, tunnel key and AI model are kept in data/.

Update (use the same PB_CHANNEL and PB_AI as before)
git pull
docker compose -f docker/docker-compose.yml build --no-cache
docker compose -f docker/docker-compose.yml up -d
