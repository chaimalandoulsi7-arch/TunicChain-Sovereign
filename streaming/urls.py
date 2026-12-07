from django.urls import path

from .views import sse_events

urlpatterns = [path("events/", sse_events, name="sse-events")]
