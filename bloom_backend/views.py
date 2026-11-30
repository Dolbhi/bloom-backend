from django.http import JsonResponse


def health_check(request):
    """Lightweight liveness endpoint used by hosting health checks."""
    return JsonResponse({"status": "ok"})
