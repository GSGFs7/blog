from django.db import models

from core.field import FernetField


class Captcha(models.Model):
    class Mode(models.TextChoices):
        NONE = "none", "No verification"
        POW = "pow", "Proof of work"
        TURNSTILE = "turnstile", "Cloudflare Turnstile"

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    allow_comments = models.BooleanField(default=False)
    mode = models.CharField(max_length=9, choices=Mode.choices, default=Mode.POW)

    allow_anonymous = models.BooleanField(default=False)
    anonymous_mode = models.CharField(
        max_length=9, choices=Mode.choices, default=Mode.POW
    )
    anonymous_require_review = models.BooleanField(default=False)

    turnstile_hostnames = models.CharField(max_length=1024, blank=True)
    turnstile_site_key = models.CharField(max_length=255, blank=True)
    turnstile_secret = FernetField(blank=True, default="")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1), name="captcha_singleton"),
        ]

    @classmethod
    async def acurrent(cls):
        return await cls.objects.filter(pk=1).afirst() or cls()

    @classmethod
    def current(cls):
        return cls.objects.filter(pk=1).first() or cls()
