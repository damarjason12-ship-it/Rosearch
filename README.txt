ROSEARCH - CLEAN REBUILD

FILES
- app.py: bot startup, discovery scanner, posting, CCU tracker, /forcescan, /graph
- config.py: environment variables
- database.py: SQLite persistence and migrations
- roblox_api.py: Roblox discovery and game data
- claims.py: claim buttons, DM proof, /scout, /setmain
- deals.py: /gcrequest, staff review buttons, /leaderboard
- assistant.py: /scan and Gemini-powered mention assistant
- requirements.txt: dependencies

BOT-HOSTING STARTUP
Startup file: app.py
Python runtime: use a Python version supported by your host and the installed discord.py/aiohttp wheels.
Install dependencies from requirements.txt.

ENVIRONMENT VARIABLES
DISCORD_TOKEN
NORMAL_CHANNEL_ID
TINY_CHANNEL_ID
PRIORITY_CHANNEL_ID
GC_REVIEW_CHANNEL_ID
GEMINI_API_KEY
Optional: GEMINI_MODEL, DB_PATH, SCAN_INTERVAL_MINUTES, CCU_TRACK_INTERVAL_MINUTES, MAX_POSTS_PER_SCAN

IMPORTANT
1. Enable Message Content Intent in the Discord Developer Portal for mention and DM proof handling.
2. Give the bot View Channel, Send Messages, Embed Links, Attach Files, Create Public Threads, Send Messages in Threads, and Read Message History permissions.
3. Enable Manage Server for staff who approve/deny GC requests.
4. Do not commit DISCORD_TOKEN or GEMINI_API_KEY to GitHub.
5. Roblox discovery endpoints can change or rate-limit. If Roblox changes its public search API, the discovery method in roblox_api.py may need adjustment.
6. The 7-day chart range is illustrative, not a predictive model.
7. Keep the same persistent rosearch.db file between restarts if you want to retain scout points and history.
