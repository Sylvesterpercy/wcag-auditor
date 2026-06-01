from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods
from django.core.paginator import Paginator
from django.db.models import Count, Q
from .models import Project


def dashboard(request):
    if not request.user.is_authenticated:
        return render(request, 'landing.html')

    from analyzer.models import Issue, PageResult

    all_projects = Project.objects.filter(user=request.user).annotate(
        page_count=Count('pages', distinct=True),
        issue_count=Count('pages__issues', distinct=True),
        pass_pages=Count('pages__result', filter=Q(pages__result__compliance_status='pass'), distinct=True),
        partial_pages=Count('pages__result', filter=Q(pages__result__compliance_status='partial'), distinct=True),
        analyzed_pages=Count('pages__result', distinct=True),
    ).order_by('-created_at')

    search_query = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()

    if search_query:
        all_projects = all_projects.filter(domain__icontains=search_query)
    if status_filter:
        all_projects = all_projects.filter(status=status_filter)

    paginator = Paginator(all_projects, 10)
    projects = paginator.get_page(request.GET.get('page', 1))
    for project in projects:
        analyzed = getattr(project, 'analyzed_pages', 0) or 0
        passed = getattr(project, 'pass_pages', 0) or 0
        partial = getattr(project, 'partial_pages', 0) or 0
        project.compliance_pct = round((passed + partial) / analyzed * 100, 1) if analyzed > 0 else 0

    # stats always come from the full unfiltered set so the cards don't change when filtering
    all_user_projects = Project.objects.filter(user=request.user).annotate(
        page_count=Count('pages', distinct=True)
    )
    total_projects = all_user_projects.count()
    # Use annotated page_count instead of N+1 queries
    total_pages = sum(getattr(p, 'page_count', 0) for p in all_user_projects.filter(status='done'))
    total_issues = Issue.objects.filter(page__project__user=request.user).count()
    pass_pages = PageResult.objects.filter(page__project__user=request.user, compliance_status='pass').count()
    partial_pages = PageResult.objects.filter(page__project__user=request.user, compliance_status='partial').count()
    analyzed_pages = PageResult.objects.filter(page__project__user=request.user).count()
    compliance_pct = round((pass_pages + partial_pages) / analyzed_pages * 100, 1) if analyzed_pages > 0 else 0
    active_projects = all_user_projects.filter(status__in=['pending', 'crawling', 'analyzing']).count()
    failed_projects = all_user_projects.filter(status='failed').count()

    return render(request, 'crawler/dashboard.html', {
        'projects': projects,
        'total_projects': total_projects,
        'active_projects': active_projects,
        'failed_projects': failed_projects,
        'total_pages': total_pages,
        'total_issues': total_issues,
        'compliance_pct': compliance_pct,
        'search_query': search_query,
        'status_filter': status_filter,
        'filtered_count': all_projects.count(),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def create_project(request):
    if request.method == 'POST':
        domain = request.POST.get('domain', '').strip()
        wcag_level = request.POST.get('wcag_level', 'AA')
        max_depth = int(request.POST.get('max_depth', 5) or 5)
        max_pages = int(request.POST.get('max_pages', 20) or 20)
        scan_type = request.POST.get('scan_type', 'full')

        project = Project.objects.create(
            user=request.user,
            domain=domain,
            wcag_level=wcag_level,
            max_depth=max_depth,
            max_pages=max_pages,
            status='crawling',
        )

        if scan_type == 'quick':
            from crawler.tasks import fast_scan
            fast_scan.delay(project.pk)
        else:
            from crawler.tasks import crawl_and_analyze
            crawl_and_analyze.delay(project.pk)

        return redirect('crawler:project_detail', pk=project.pk)

    default_max_depth = 5
    default_max_pages = 20
    estimated_minutes = max(1, round(default_max_pages / 10))
    return render(request, 'crawler/wizard_step1.html', {
        'default_max_depth': default_max_depth,
        'default_max_pages': default_max_pages,
        'estimated_minutes': estimated_minutes,
    })


@login_required
def project_detail(request, pk):
    from analyzer.models import Issue

    project = get_object_or_404(Project, pk=pk, user=request.user)
    pages = project.pages.all().order_by('url')
    failed_pages_count = pages.filter(status='failed').count()
    completed_pages_count = pages.filter(status='analyzed').count()
    total_issues = Issue.objects.filter(page__project=project).count()

    return render(request, 'crawler/project_detail.html', {
        'project': project,
        'pages': pages,
        'failed_pages_count': failed_pages_count,
        'completed_pages_count': completed_pages_count,
        'total_issues': total_issues,
    })


@login_required
@require_http_methods(['POST'])
def start_scan(request, pk):
    project = get_object_or_404(Project, pk=pk, user=request.user)
    if request.method == 'POST':
        from crawler.tasks import crawl_and_analyze
        project.status = 'crawling'
        project.save()
        crawl_and_analyze.delay(project.pk)
    return redirect('crawler:project_detail', pk=project.pk)


@login_required
@require_http_methods(['POST'])
def start_fast_scan(request, pk):
    project = get_object_or_404(Project, pk=pk, user=request.user)
    if request.method == 'POST':
        from analyzer.models import Issue, PageResult
        from crawler.tasks import fast_scan

        Issue.objects.filter(page__project=project).delete()
        PageResult.objects.filter(page__project=project).delete()
        project.pages.all().delete()

        project.status = 'crawling'
        project.pages_crawled = 0
        project.pages_analyzed = 0
        project.total_pages_count = 0
        project.save()
        fast_scan.delay(project.pk)
    return redirect('crawler:project_detail', pk=project.pk)


@login_required
@require_http_methods(['POST'])
def rescan_project(request, pk):
    project = get_object_or_404(Project, pk=pk, user=request.user)
    if request.method == 'POST':
        from analyzer.models import Issue, PageResult
        from crawler.tasks import crawl_and_analyze

        Issue.objects.filter(page__project=project).delete()
        PageResult.objects.filter(page__project=project).delete()
        project.pages.all().delete()

        project.status = 'crawling'
        project.save()
        crawl_and_analyze.delay(project.pk)
    return redirect('crawler:project_detail', pk=project.pk)


@login_required
@require_http_methods(['GET', 'POST'])
def delete_project(request, pk):
    project = get_object_or_404(Project, pk=pk, user=request.user)
    if request.method == 'POST':
        project.delete()
        return redirect('crawler:dashboard')
    return render(request, 'crawler/delete_confirm.html', {'project': project})


def project_progress(request, pk):
    from django.http import JsonResponse
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'unauthorized'}, status=401)
    project = get_object_or_404(Project, pk=pk, user=request.user)
    return JsonResponse({
        'status': project.status,
        'pages_crawled': project.pages_crawled,
        'pages_analyzed': project.pages_analyzed,
        'total_pages_count': project.total_pages_count,
        'max_pages': project.max_pages,
        'pages_count': project.pages.count(),
        'current_phase': project.current_phase,
    })


@login_required
@require_http_methods(['POST'])
def retry_failed(request, pk):
    project = get_object_or_404(Project, pk=pk, user=request.user)
    if request.method == 'POST' and project.pages.filter(status='failed').exists():
        from crawler.tasks import retry_failed_pages
        retry_failed_pages.delay(project.pk)
    return redirect('crawler:project_detail', pk=project.pk)
