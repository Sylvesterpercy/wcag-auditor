from django.contrib import admin
from .models import Rule, Issue, PageResult

@admin.register(Rule)
class RuleAdmin(admin.ModelAdmin):
    list_display = ('wcag_id', 'title', 'level', 'category', 'check_type', 'is_active')
    list_filter = ('level', 'category', 'check_type', 'is_active')

@admin.register(Issue)
class IssueAdmin(admin.ModelAdmin):
    list_display = ('rule', 'page', 'severity', 'confidence')
    list_filter = ('severity', 'rule__level')

@admin.register(PageResult)
class PageResultAdmin(admin.ModelAdmin):
    list_display = ('page', 'compliance_status', 'total_issues')
    list_filter = ('compliance_status',)
