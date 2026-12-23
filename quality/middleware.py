from .reminders import kick


class DailyJobsMiddleware:
    """Starts the once-a-day reminder job on the first request of each day."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if not request.path.startswith(("/static/", "/healthz")):
            kick()
        return response
