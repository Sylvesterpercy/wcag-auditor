from django.shortcuts import render, redirect
from django.contrib.auth import login, logout, authenticate, update_session_auth_hash
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods
from django.contrib import messages
from django.core.mail import send_mail
from django.conf import settings
from .models import EmailVerificationToken


@require_http_methods(['GET', 'POST'])
def register(request):
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        email = request.POST.get('email', '').strip()
        password = request.POST.get('password', '')
        confirm = request.POST.get('confirm_password', '')

        if not username or not email or not password:
            messages.error(request, 'All fields are required.')
            return render(request, 'accounts/register.html')

        if len(username) < 3:
            messages.error(request, 'Username must be at least 3 characters.')
            return render(request, 'accounts/register.html')

        if not username.replace('_', '').replace('-', '').isalnum():
            messages.error(request, 'Username can only contain letters, numbers, hyphens and underscores.')
            return render(request, 'accounts/register.html')

        if len(password) < 8:
            messages.error(request, 'Password must be at least 8 characters.')
            return render(request, 'accounts/register.html')

        if password != confirm:
            messages.error(request, 'Passwords do not match.')
            return render(request, 'accounts/register.html')

        if User.objects.filter(username=username).exists():
            messages.error(request, 'Username already taken.')
            return render(request, 'accounts/register.html')

        if User.objects.filter(email=email).exists():
            messages.error(request, 'Email already registered.')
            return render(request, 'accounts/register.html')

        user = User.objects.create_user(username=username, email=email, password=password)
        user.is_active = False
        user.save()

        from django.urls import reverse
        token_obj = EmailVerificationToken.objects.create(user=user)
        verify_url = request.build_absolute_uri(
            reverse('accounts:verify_email', args=[token_obj.token])
        )
        send_mail(
            subject='Verify your WCAG Auditor account',
            message=f'Hi {username},\n\nClick the link below to verify your email:\n{verify_url}',
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[email],
        )

        messages.success(request, 'Account created. Check your email to verify.')
        return redirect('accounts:login')

    return render(request, 'accounts/register.html')


def verify_email(request, token):
    import logging
    logger = logging.getLogger(__name__)
    try:
        token_obj = EmailVerificationToken.objects.get(token=token)
        if token_obj.is_expired():
            token_obj.delete()
            messages.error(request, 'Verification link has expired. Please request a new one.')
            logger.warning(f'Expired token used for verification: {token}')
            return redirect('accounts:login')
        
        user = token_obj.user
        user.is_active = True
        user.save()
        token_obj.delete()
        messages.success(request, 'Email verified. You can now log in.')
        logger.info(f'User {user.username} verified their email')
    except EmailVerificationToken.DoesNotExist:
        messages.error(request, 'Invalid or expired verification link.')
        logger.warning(f'Invalid token used for verification: {token}')
    return redirect('accounts:login')


@require_http_methods(['GET', 'POST'])
def user_login(request):
    if request.user.is_authenticated:
        return redirect('/')

    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        user = authenticate(request, username=username, password=password)

        if user is not None:
            login(request, user)
            return redirect('/')
        else:
            messages.error(request, 'Invalid username or password.')

    return render(request, 'accounts/login.html')


@require_http_methods(['POST'])
def user_logout(request):
    logout(request)
    return redirect('/')


@login_required
@require_http_methods(['GET', 'POST'])
def profile(request):
    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'update_info':
            email = request.POST.get('email')
            if email and email != request.user.email:
                if User.objects.filter(email=email).exclude(pk=request.user.pk).exists():
                    messages.error(request, 'Email already in use.')
                else:
                    request.user.email = email
                    request.user.save()
                    messages.success(request, 'Email updated successfully.')
            else:
                messages.info(request, 'No changes made.')

        elif action == 'change_password':
            current = request.POST.get('current_password')
            new_pass = request.POST.get('new_password')
            confirm = request.POST.get('confirm_password')

            if not request.user.check_password(current):
                messages.error(request, 'Current password is incorrect.')
            elif new_pass != confirm:
                messages.error(request, 'New passwords do not match.')
            elif len(new_pass) < 8:
                messages.error(request, 'Password must be at least 8 characters.')
            else:
                request.user.set_password(new_pass)
                request.user.save()
                update_session_auth_hash(request, request.user)
                messages.success(request, 'Password changed successfully.')

    # scan history stats
    from crawler.models import Project
    from analyzer.models import Issue, PageResult

    projects = Project.objects.filter(user=request.user).order_by('-created_at')
    total_projects = projects.count()
    done_projects = projects.filter(status='done')
    total_pages = sum(p.pages.count() for p in done_projects)
    total_issues = Issue.objects.filter(page__project__user=request.user).count()
    pass_pages = PageResult.objects.filter(page__project__user=request.user, compliance_status='pass').count()
    partial_pages_count = PageResult.objects.filter(page__project__user=request.user, compliance_status='partial').count()
    analyzed_pages = PageResult.objects.filter(page__project__user=request.user).count()
    compliance_pct = round((pass_pages + partial_pages_count) / analyzed_pages * 100, 1) if analyzed_pages > 0 else 0
    recent_projects = projects[:5]

    return render(request, 'accounts/profile.html', {
        'user': request.user,
        'total_projects': total_projects,
        'total_pages': total_pages,
        'total_issues': total_issues,
        'compliance_pct': compliance_pct,
        'recent_projects': recent_projects,
    })
