import uuid

from django.db import models


class Attempt(models.Model):
    session_key = models.CharField(max_length=40)
    track = models.CharField(max_length=12)
    run = models.UUIDField(default=uuid.uuid4)
    answers = models.JSONField(default=list)
    preference = models.CharField(max_length=32, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["session_key", "track"], name="one_attempt_per_track"),
        ]
