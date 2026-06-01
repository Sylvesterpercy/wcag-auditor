import time
import requests
from django.conf import settings


def _call_llm(prompt, max_tokens=150):
    import logging
    logger = logging.getLogger(__name__)
    
    if not settings.GROQ_API_KEY:
        logger.error('GROQ_API_KEY is not configured')
        return ''
    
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

    import logging
    logger = logging.getLogger(__name__)
    
    for attempt in range(3):
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=30)

            if resp.status_code == 200:
                return resp.json()['choices'][0]['message']['content'].strip()

            # Handle rate limiting
            if resp.status_code == 429:
                wait = min(int(resp.headers.get('retry-after', 60)) + 2, 90)
                logger.warning(f'Rate limited by LLM API, waiting {wait}s before retry')
                time.sleep(wait)
                continue
            
            # Handle server errors (500, 503) - retry
            if resp.status_code in (500, 502, 503):
                logger.warning(f'LLM API returned {resp.status_code}, retrying...')
                if attempt < 2:
                    time.sleep(5 * (attempt + 1))
                    continue
                return ''
            
            # Handle client errors (400, 401, 403) - don't retry
            if 400 <= resp.status_code < 500:
                logger.error(f'LLM API client error {resp.status_code}: {resp.text[:200]}')
                return ''
            
            logger.error(f'Unexpected status code from LLM API: {resp.status_code}')
            return ''

        except requests.Timeout:
            logger.warning(f'LLM API timeout on attempt {attempt+1}')
            if attempt < 2:
                time.sleep(5 * (attempt + 1))
        except requests.RequestException as e:
            logger.warning(f'LLM API request failed on attempt {attempt+1}: {str(e)}')
            if attempt < 2:
                time.sleep(5)
        except Exception as e:
            logger.exception(f'Unexpected error calling LLM API on attempt {attempt+1}: {str(e)}')
            if attempt < 2:
                time.sleep(5)

    return ''


def explain_and_fix(rule_id, rule_title, issue_message, element_snippet=''):
    import logging
    import json
    logger = logging.getLogger(__name__)
    
    if element_snippet and len(element_snippet) > 150:
        element_snippet = element_snippet[:150] + '...'

    snippet_part = f"\nElement: {element_snippet}" if element_snippet else ""

    prompt = f"""You are an accessibility expert. Respond with ONLY valid JSON in this exact format:
{{
  "explanation": "<max 2 sentences, under 60 words, why it matters and who is affected>",
  "fix": "<max 1 sentence, under 50 words, direct actionable fix>"
}}

WCAG Rule: {rule_id} - {rule_title}
Issue: {issue_message[:200]}{snippet_part}

Respond with only JSON, no other text."""

    raw = _call_llm(prompt, max_tokens=150)

    explanation = ''
    fix = ''
    try:
        data = json.loads(raw)
        explanation = data.get('explanation', '')[:200]
        fix = data.get('fix', '')[:150]
    except (json.JSONDecodeError, ValueError):
        logger.warning(f'Failed to parse LLM response as JSON: {raw[:100]}')
        # Fallback to line-based parsing if JSON parsing fails
        for line in raw.splitlines():
            line = line.strip()
            if line.startswith('EXPLANATION:'):
                explanation = line.replace('EXPLANATION:', '').strip()[:200]
            elif line.startswith('FIX:'):
                fix = line.replace('FIX:', '').strip()[:150]

    return {'explanation': explanation, 'fix': fix}


def analyze_heuristic_rule(rule_id, rule_title, rule_description, page_text):
    import logging
    import json
    logger = logging.getLogger(__name__)
    
    prompt = f"""You are a WCAG accessibility auditor. Respond with ONLY valid JSON in this exact format:
{{
  "result": "pass" or "fail",
  "reason": "<1 sentence explaining why, under 40 words>"
}}

Analyze this page content for the following accessibility rule:
Rule: {rule_id} - {rule_title}
Description: {rule_description}

Page content sample:
{page_text[:800] if page_text else ''}

Respond with only JSON, no other text."""

    raw = _call_llm(prompt, max_tokens=80)

    result = 'unknown'
    reason = ''
    try:
        data = json.loads(raw)
        result = data.get('result', 'unknown').lower()
        reason = data.get('reason', '')[:100]
        if result not in ('pass', 'fail'):
            result = 'unknown'
    except (json.JSONDecodeError, ValueError):
        logger.warning(f'Failed to parse LLM response as JSON: {raw[:100]}')
        # Fallback to line-based parsing
        for line in raw.splitlines():
            line = line.strip()
            if line.upper().startswith('PASS'):
                result = 'pass'
                reason = line.split(':', 1)[-1].strip() if ':' in line else ''
            elif line.upper().startswith('FAIL'):
                result = 'fail'
                reason = line.split(':', 1)[-1].strip() if ':' in line else ''
            elif line.startswith('REASON:'):
                reason = line.replace('REASON:', '').strip()[:100]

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
