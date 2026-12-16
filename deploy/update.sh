#!/usr/bin/env bash
# Met à jour le bot depuis GitHub puis le redémarre.
# Usage (sur le VPS, en root) : bash /home/botrp/bot/deploy/update.sh
# .env et data/ ne sont pas touchés (ils ne sont pas dans le dépôt).
set -euo pipefail
cd /home/botrp/bot
sudo -u botrp git pull --ff-only
sudo -u botrp .venv/bin/pip install -q -r requirements.txt
systemctl restart botrp
systemctl --no-pager status botrp | head -5
