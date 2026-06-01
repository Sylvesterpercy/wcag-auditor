import csv
from django.http import HttpResponse
from analyzer.models import Issue


def export_csv(project):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="wcag_report_{project.pk}.csv"'

    writer = csv.writer(response)
    writer.writerow(['Page URL', 'Rule ID', 'Rule Title', 'Level', 'Severity', 'Message', 'Fix Suggestion'])

    issues = Issue.objects.filter(page__project=project).select_related('page', 'rule').order_by('page__url')
    for issue in issues:
        writer.writerow([
            issue.page.url,
            issue.rule.wcag_id,
            issue.rule.title,
            issue.rule.level,
            issue.severity,
            issue.message,
            issue.fix,
        ])

    return response


def export_pdf(project):
    from django.template.loader import render_to_string
    from django.http import HttpResponse
    from django.db.models import Count
    from io import BytesIO
    from xhtml2pdf import pisa
    from analyzer.models import Issue, PageResult

    pages = project.pages.prefetch_related('issues__rule', 'result').order_by('url')

    total_pages = pages.count()
    analyzed_pages = PageResult.objects.filter(page__project=project).count()
    pass_pages = PageResult.objects.filter(page__project=project, compliance_status='pass').count()
    fail_pages = PageResult.objects.filter(page__project=project, compliance_status='fail').count()
    partial_pages = PageResult.objects.filter(page__project=project, compliance_status='partial').count()
    total_issues = Issue.objects.filter(page__project=project).count()
    critical = Issue.objects.filter(page__project=project, severity='critical').count()
    serious  = Issue.objects.filter(page__project=project, severity='serious').count()
    moderate = Issue.objects.filter(page__project=project, severity='moderate').count()
    minor    = Issue.objects.filter(page__project=project, severity='minor').count()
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

    html_string = render_to_string('reports/pdf_report.html', {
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

    buffer = BytesIO()
    pisa.CreatePDF(html_string, dest=buffer)
    buffer.seek(0)

    response = HttpResponse(buffer, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="wcag_report_{project.pk}.pdf"'
    return response
