import time
import requests
from django.conf import settings


def _call_llm(prompt, max_tokens=150):
    url = 'https://api.groq.com/openai/v1/chat/completions'
    headers = {
        'Authorization': f'Bearer {settings.GROQ_API_KEY}',
        'Content-Type': 'application/json',
    }
    payload = {
        'model': settings.GROQ_MODEL,
        'messages': [{'role': 'user', 'content': prompt}],
        'temperature': 0.3,
        'max_tokens': max_tokens,
    }

    for attempt in range(3):
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=30)

            if resp.status_code == 200:
                return resp.json()['choices'][0]['message']['content'].strip()

            if resp.status_code == 429:
                # respect the retry-after header so we don't keep hammering the API
                wait = min(int(resp.headers.get('retry-after', 60)) + 2, 90)
                time.sleep(wait)
                continue

            return ''

        except Exception:
            if attempt < 2:
                time.sleep(5)

    return ''


def explain_and_fix(rule_id, rule_title, issue_message, element_snippet=''):
    if element_snippet and len(element_snippet) > 150:
        element_snippet = element_snippet[:150] + '...'

    snippet_part = f"\nElement: {element_snippet}" if element_snippet else ""

    prompt = f"""You are an accessibility expert. Answer in exactly this format:
EXPLANATION: <max 2 sentences, under 60 words, why it matters and who is affected>
FIX: <max 1 sentence, under 50 words, direct actionable fix>

WCAG Rule: {rule_id} - {rule_title}
Issue: {issue_message[:200]}{snippet_part}

Do not repeat long text from the issue. Be concise."""

    raw = _call_llm(prompt, max_tokens=150)

    explanation = ''
    fix = ''
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith('EXPLANATION:'):
            explanation = line.replace('EXPLANATION:', '').strip()
        elif line.startswith('FIX:'):
            fix = line.replace('FIX:', '').strip()

    if not explanation and raw:
        explanation = raw.split('\n')[0][:200]
    if not fix and len(raw.split('\n')) > 1:
        fix = raw.split('\n')[1][:150]

    return {'explanation': explanation, 'fix': fix}


def analyze_heuristic_rule(rule_id, rule_title, rule_description, page_text):
    prompt = f"""You are a WCAG accessibility auditor.

Analyze this page content for the following accessibility rule:
Rule: {rule_id} - {rule_title}
Description: {rule_description}

Page content sample:
{page_text[:800] if page_text else ''}

Answer in exactly this format:
PASS or FAIL: <one word>
REASON: <1 sentence explaining why, under 40 words>

Be strict and concise."""

    raw = _call_llm(prompt, max_tokens=80)

    result = 'unknown'
    reason = ''
    for line in raw.splitlines():
        line = line.strip()
        if line.upper().startswith('PASS'):
            result = 'pass'
            reason = line.split(':', 1)[-1].strip() if ':' in line else ''
        elif line.upper().startswith('FAIL'):
            result = 'fail'
            reason = line.split(':', 1)[-1].strip() if ':' in line else ''
        elif line.startswith('REASON:'):
            reason = line.replace('REASON:', '').strip()

    return {'result': result, 'reason': reason}


def generate_page_summary(page_url, issues_summary, compliance_status):
    prompt = f"""You are an accessibility expert writing a brief page audit summary.

Page: {page_url}
Compliance: {compliance_status.upper()}
Issues found: {issues_summary}

Write a 2-sentence summary of this page's accessibility status.
Be professional and concise. Under 60 words."""

    return _call_llm(prompt, max_tokens=100)


def generate_audit_summary(domain, wcag_level, total_pages, pass_pages, fail_pages, total_issues, top_issues):
    prompt = f"""You are an accessibility auditor writing an executive summary.

Website: {domain}
WCAG Level: {wcag_level}
Pages scanned: {total_pages}
Pages passing: {pass_pages}
Pages failing: {fail_pages}
Total issues: {total_issues}
Most common issues: {top_issues}

Write a 3-sentence audit summary for a non-technical audience.
Be professional and concise. Under 80 words."""

    return _call_llm(prompt, max_tokens=120)


def generate_ada_narrative(domain, wcag_level, compliance_pct, top_issues):
    prompt = f"""You are a legal accessibility consultant writing an ADA compliance statement.

Website: {domain}
WCAG Level tested: {wcag_level}
Compliance rate: {compliance_pct}%
Key issues found: {top_issues}

Write a professional 2-3 sentence ADA compliance statement.
If compliance is high (>80%), frame it positively.
If low (<50%), note the gaps clearly.
Under 80 words. Professional legal tone."""

    return _call_llm(prompt, max_tokens=120)


def explain_issue(rule_id, rule_title, issue_message, element_snippet=''):
    return explain_and_fix(rule_id, rule_title, issue_message, element_snippet)['explanation']


def recommend_fix(rule_id, rule_title, issue_message, element_snippet=''):
    return explain_and_fix(rule_id, rule_title, issue_message, element_snippet)['fix']


def test_llm():
    return _call_llm("Say OK", max_tokens=5)
