from django.db import models


class Holiday(models.Model):
    """A day nobody is due in. Sundays are holidays without a row here."""

    class Source(models.TextChoices):
        OFFICE = 'office', 'Added by the office'
        TAMIL_NADU = 'tamil_nadu', 'Tamil Nadu government'
        INDIA = 'india', 'Government of India'

    date = models.DateField(unique=True)
    name = models.CharField(max_length=150)
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.OFFICE)
    # the office renamed a government one: fetching again leaves it as they wrote it
    edited = models.BooleanField(default=False)
    # the office removed a government one: kept, so fetching again does not bring it back
    is_removed = models.BooleanField(default=False)

    class Meta:
        ordering = ['date']

    def __str__(self):
        return f'{self.name} on {self.date}'
