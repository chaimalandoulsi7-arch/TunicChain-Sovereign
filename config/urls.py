from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path
from django.views.decorators.csrf import csrf_exempt

from graphql_api.schema import TunicGraphQLView, schema

urlpatterns = [
    path("health/", lambda request: JsonResponse({"status": "ok"}), name="health"),
    path("admin/", admin.site.urls),
    path("api/auth/", include("core.auth_urls")),
    path("api/v1/", include("core.urls")),
    path("api/v1/", include("agent.urls")),
    path("api/v1/", include("integrations.urls")),
    path("api/v1/stream/", include("streaming.urls")),
    # JWT bearer auth (no cookies) -> CSRF not applicable; GraphiQL IDE served on GET
    path("graphql/", csrf_exempt(TunicGraphQLView.as_view(schema=schema))),
]
