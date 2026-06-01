from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from crawler.models import Page, Project
from .models import Issue, PageResult


@login_required
def run_analysis(request, pk):
    project = get_object_or_404(Project, pk=pk, user=request.user)
    if request.method == 'POST':
        from analyzer.tasks import analyze_project
        project.status = 'analyzing'
        project.save()
        analyze_project.delay(project.pk)
    return redirect('crawler:project_detail', pk=project.pk)


@login_required
def page_report(request, pk):
    page = get_object_or_404(Page, pk=pk, project__user=request.user)
    issues = page.issues.select_related('rule').order_by('severity', 'rule__wcag_id')
    result = getattr(page, 'result', None)

    counts = {
        'critical': issues.filter(severity='critical').count(),
        'serious': issues.filter(severity='serious').count(),
        'moderate': issues.filter(severity='moderate').count(),
        'minor': issues.filter(severity='minor').count(),
    }

    return render(request, 'analyzer/page_report.html', {
        'page': page,
        'issues': issues,
        'result': result,
        'counts': counts,
    })
