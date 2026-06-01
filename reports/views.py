from django.shortcuts import render, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.db.models import Q, Count
from crawler.models import Project
from analyzer.models import Issue, PageResult


@login_required
def all_reports(request):
    projects = Project.objects.filter(user=request.user, status='done').order_by('-updated_at')
    return render(request, 'reports/all_reports.html', {'projects': projects})


@login_required
def recent_scans(request):
    projects = Project.objects.filter(user=request.user).order_by('-updated_at')[:10]
    return render(request, 'reports/recent_scans.html', {'projects': projects})


@login_required
def failed_audits(request):
    # include projects where status=failed AND done projects where every page failed
    done_with_all_failed = [
        p.pk for p in Project.objects.filter(user=request.user, status='done')
        if p.pages.exists() and p.pages.filter(status='failed').count() == p.pages.count()
    ]
    projects = Project.objects.filter(
        Q(user=request.user, status='failed') | Q(pk__in=done_with_all_failed)
    ).order_by('-updated_at')
    return render(request, 'reports/failed_audits.html', {'projects': projects})


def project_report(request, pk):
    if request.user.is_authenticated:
        project = get_object_or_404(Project, pk=pk, user=request.user)
    else:
        project = get_object_or_404(Project, pk=pk)

    pages = project.pages.prefetch_related('issues__rule', 'result').order_by('url')

    total_pages = pages.count()
    analyzed_pages = PageResult.objects.filter(page__project=project).count()
    pass_pages = PageResult.objects.filter(page__project=project, compliance_status='pass').count()
    fail_pages = PageResult.objects.filter(page__project=project, compliance_status='fail').count()
    partial_pages = PageResult.objects.filter(page__project=project, compliance_status='partial').count()

    total_issues = Issue.objects.filter(page__project=project).count()
    critical = Issue.objects.filter(page__project=project, severity='critical').count()
    serious = Issue.objects.filter(page__project=project, severity='serious').count()
    moderate = Issue.objects.filter(page__project=project, severity='moderate').count()
    minor = Issue.objects.filter(page__project=project, severity='minor').count()

    # compliant = pages with no critical or serious issues (pass + partial)
    compliant_pages = pass_pages + partial_pages
    compliance_pct = round(compliant_pages / analyzed_pages * 100, 1) if analyzed_pages > 0 else 0

    if compliance_pct == 100:
        ada_statement = f"This site aligns with ADA accessibility expectations based on WCAG {project.wcag_level} checks."
        ada_status = 'pass'
    elif compliance_pct >= 50:
        ada_statement = f"This site partially meets WCAG {project.wcag_level} requirements. Some pages have accessibility gaps."
        ada_status = 'partial'
    else:
        ada_statement = f"This site does not meet WCAG {project.wcag_level} requirements. Significant accessibility issues were found."
        ada_status = 'fail'

    grouped_issues = (
        Issue.objects.filter(page__project=project)
        .values('rule__wcag_id', 'rule__title', 'rule__level', 'severity')
        .annotate(count=Count('id'))
        .order_by('-count')
    )

    return render(request, 'reports/project_report.html', {
        'project': project,
        'pages': pages,
        'total_pages': total_pages,
        'analyzed_pages': analyzed_pages,
        'pass_pages': pass_pages,
        'fail_pages': fail_pages,
        'partial_pages': partial_pages,
        'total_issues': total_issues,
        'critical': critical,
        'serious': serious,
        'moderate': moderate,
        'minor': minor,
        'compliance_pct': compliance_pct,
        'ada_statement': ada_statement,
        'ada_status': ada_status,
        'grouped_issues': grouped_issues,
    })


def export_report(request, pk, format):
    if request.user.is_authenticated:
        project = get_object_or_404(Project, pk=pk, user=request.user)
    else:
        project = get_object_or_404(Project, pk=pk)

    if format == 'csv':
        from reports.exporters import export_csv
        return export_csv(project)
    elif format == 'pdf':
        from reports.exporters import export_pdf
        return export_pdf(project)
    return HttpResponse(status=400)
