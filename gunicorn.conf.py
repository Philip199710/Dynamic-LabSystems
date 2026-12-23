# Gunicorn reads this file automatically when started from the project folder.
# Settings given on the start command (such as --workers) still take priority.
#
# Restart each worker after a few hundred requests (staggered, so they never
# all restart together). Chart and PDF drawing leave memory behind; recycling
# workers keeps the server well under its memory limit over long uptimes.
max_requests = 400
max_requests_jitter = 80

# Give slow PDF certificates time to finish instead of killing the worker.
timeout = 60
