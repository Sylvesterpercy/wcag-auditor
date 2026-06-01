from django.db import models
from django.contrib.auth.models import User


class Project(models.Model):
    WCAG_LEVELS = [('A', 'A'), ('AA', 'AA'), ('AAA', 'AAA')]
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('crawling', 'Crawling'),
        ('analyzing', 'Analyzing'),
        ('done', 'Done'),
        ('failed', 'Failed'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='projects', null=True)
    domain = models.URLField(max_length=500)
    wcag_level = models.CharField(max_length=3, choices=WCAG_LEVELS, default='AA')
    max_depth = models.IntegerField(default=5)
    max_pages = models.IntegerField(default=200)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    # progress tracking
    pages_crawled = models.IntegerField(default=0)
    pages_analyzed = models.IntegerField(default=0)
    total_pages_count = models.IntegerField(default=0)
    current_phase = models.IntegerField(default=0)  # 1=crawling 2=analyzing 3=ai 4=report
    ai_audit_summary = models.TextField(blank=True)
    ai_ada_narrative = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.domain} [{self.wcag_level}]"


class Page(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('crawled', 'Crawled'),
        ('analyzed', 'Analyzed'),
        ('failed', 'Failed'),
    ]

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='pages')
    url = models.URLField(max_length=2000)
    html_snapshot = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    status_code = models.IntegerField(null=True, blank=True)
    crawled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ('project', 'url')

    def __str__(self):
        return self.url
