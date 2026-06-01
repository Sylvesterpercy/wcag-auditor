from django.db import models
from crawler.models import Page


class Rule(models.Model):
    LEVEL_CHOICES = [('A', 'A'), ('AA', 'AA'), ('AAA', 'AAA')]
    CHECK_TYPES = [
        ('deterministic', 'Deterministic'),
        ('heuristic', 'Heuristic'),
        ('llm', 'LLM'),
    ]
    CATEGORIES = [
        ('Perceivable', 'Perceivable'),
        ('Operable', 'Operable'),
        ('Understandable', 'Understandable'),
        ('Robust', 'Robust'),
    ]

    wcag_id = models.CharField(max_length=20, unique=True)   # e.g. "1.1.1"
    title = models.CharField(max_length=200)
    level = models.CharField(max_length=3, choices=LEVEL_CHOICES)
    category = models.CharField(max_length=20, choices=CATEGORIES)
    check_type = models.CharField(max_length=20, choices=CHECK_TYPES, default='deterministic')
    description = models.TextField()
    fix_suggestion = models.TextField()
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.wcag_id} - {self.title} [{self.level}]"


class Issue(models.Model):
    SEVERITY_CHOICES = [
        ('critical', 'Critical'),
        ('serious', 'Serious'),
        ('moderate', 'Moderate'),
        ('minor', 'Minor'),
    ]

    page = models.ForeignKey(Page, on_delete=models.CASCADE, related_name='issues')
    rule = models.ForeignKey(Rule, on_delete=models.CASCADE, related_name='issues')
    severity = models.CharField(max_length=20, choices=SEVERITY_CHOICES)
    message = models.TextField()
    fix = models.TextField(blank=True)
    element_snippet = models.TextField(blank=True)
    confidence = models.FloatField(default=1.0)
    # AI-generated fields
    ai_explanation = models.TextField(blank=True)   # why this issue matters
    ai_fix = models.TextField(blank=True)           # context-aware fix recommendation
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.rule.wcag_id} on {self.page.url} [{self.severity}]"


class PageResult(models.Model):
    COMPLIANCE_CHOICES = [
        ('pass', 'Pass'),
        ('fail', 'Fail'),
        ('partial', 'Partial'),
    ]

    page = models.OneToOneField(Page, on_delete=models.CASCADE, related_name='result')
    compliance_status = models.CharField(max_length=10, choices=COMPLIANCE_CHOICES)
    total_issues = models.IntegerField(default=0)
    critical_count = models.IntegerField(default=0)
    serious_count = models.IntegerField(default=0)
    moderate_count = models.IntegerField(default=0)
    minor_count = models.IntegerField(default=0)
    ai_summary = models.TextField(blank=True)   # AI page summary
    analyzed_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.page.url} — {self.compliance_status}"
