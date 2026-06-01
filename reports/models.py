from django.db import models
from crawler.models import Project


class Report(models.Model):
    FORMAT_CHOICES = [('pdf', 'PDF'), ('csv', 'CSV')]
    STATUS_CHOICES = [('pending', 'Pending'), ('ready', 'Ready'), ('failed', 'Failed')]

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='reports')
    format = models.CharField(max_length=5, choices=FORMAT_CHOICES)
    file_path = models.FileField(upload_to='reports/', blank=True, null=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Report [{self.format}] for {self.project.domain}"
