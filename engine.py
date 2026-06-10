"""
LLM-powered ESL Feedback Engine.

Two key functions:
  1. generate_feedback(essay_text, level, teacher_preferences) -> list of feedback items
  2. build_preference_profile(corrections) -> teacher preference summary for the prompt

The feedback loop works like this:
  - AI generates feedback
  - Teacher reviews, edits, accepts, or deletes each item
  - Corrections are stored
  - Preference profile is updated from corrections
  - Next essay uses the updated profile to match teacher's style
"""
import json
import re
from openai import OpenAI
from config import Config
from database import (
    get_corrections, get_all_preferences, set_preference,
    save_correction, update_feedback_item
)


def get_client():
    return OpenAI(
        api_key=Config.OPENAI_API_KEY,
        base_url=Config.OPENAI_BASE_URL if Config.OPENAI_BASE_URL != 'https://api.openai.com/v1' else None
    )


# ---------------------------------------------------------------------------
# System prompt — the base instructions for the LLM
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """You are an expert ESL writing feedback assistant. Your job is to analyze student writing and provide structured, pedagogical feedback that helps English learners improve.

## Feedback Categories
You MUST categorize each issue into exactly one of these categories:
- **Grammar**: verb tense, subject-verb agreement, articles, prepositions, word order, sentence structure
- **Vocabulary**: word choice, collocations, register/tone, word form (noun vs verb vs adjective)
- **Coherence**: paragraph organization, transitions, logical flow, topic sentences, thesis clarity
- **Mechanics**: spelling, punctuation, capitalization, formatting
- **Content**: ideas development, supporting evidence, relevance, depth of analysis

## Severity Levels
- **high**: meaning is unclear or the error is very common for the student's level
- **medium**: noticeable but doesn't impede understanding
- **low**: minor issue, stylistic preference

## Output Format
Return a JSON array of feedback items. Each item must have:
```json
{
  "error_category": "Grammar|Vocabulary|Coherence|Mechanics|Content",
  "severity": "high|medium|low",
  "original_text": "the exact text from the essay with the issue",
  "corrected_text": "the corrected version",
  "explanation": "Clear, student-friendly explanation of WHY this is an error. Use simple language appropriate for the student's level. Explain the rule, don't just state it.",
  "suggestion": "A specific, actionable suggestion for how to improve. Include an example sentence if helpful."
}
```

## Rules
1. Be encouraging. Frame feedback as growth opportunities, not failures.
2. Prioritize — don't overwhelm. For a 300-word essay, 5-10 items max. Focus on patterns, not every tiny error.
3. Match the student's level. Don't use linguistic jargon with beginners.
4. If the writing is good, say so briefly at the start with a "general_feedback" item (category: "general", severity: "none").
5. Return ONLY valid JSON. No markdown fences, no extra text.
"""

# ---------------------------------------------------------------------------
# Preference-aware prompt builder
# ---------------------------------------------------------------------------
def build_teacher_context(preferences):
    """Convert stored preferences into a context paragraph for the LLM prompt."""
    if not preferences:
        return ""

    lines = ["\n## Teacher Preferences (learned from past corrections)\n"]
    lines.append("This teacher has shown these preferences over time. Adapt your feedback style accordingly:\n")

    for key, pref in preferences.items():
        val = pref['pref_value']
        conf = pref['confidence']
        times = pref.get('times_applied', 1)
        if conf >= 0.5 or times >= 2:
            lines.append(f"- {key}: {val}")

    if len(lines) == 2:
        return ""

    return "\n".join(lines)


def build_preference_profile_from_corrections(teacher_id, conn):
    """
    Analyze a teacher's correction history and extract preference patterns.
    Returns a dict of preferences to store.
    """
    corrections = get_corrections(conn, teacher_id, limit=100)
    if not corrections:
        return {}

    # Count correction types
    type_counts = {}
    category_edits = {}
    explanation_styles = []

    for c in corrections:
        ct = c['correction_type']
        type_counts[ct] = type_counts.get(ct, 0) + 1

        cat = c['error_category']
        if cat not in category_edits:
            category_edits[cat] = 0
        category_edits[cat] += 1

        if c['corrected_explanation']:
            explanation_styles.append(c['corrected_explanation'])

    preferences = {}

    # Detect verbosity preference
    if explanation_styles:
        avg_len = sum(len(s) for s in explanation_styles) / len(explanation_styles)
        if avg_len < 80:
            preferences['explanation_style'] = 'Keep explanations very brief and concise (1-2 sentences max).'
        elif avg_len > 200:
            preferences['explanation_style'] = 'Provide detailed, thorough explanations with examples.'
        else:
            preferences['explanation_style'] = 'Use moderate-length explanations (2-3 sentences).'

    # Detect strictness preference
    total_edits = type_counts.get('edit', 0) + type_counts.get('delete', 0)
    total_items = sum(type_counts.values()) or 1
    edit_ratio = total_edits / total_items

    if edit_ratio > 0.6:
        preferences['strictness'] = 'Be thorough and flag more issues, including minor ones. This teacher prefers comprehensive feedback.'
    elif edit_ratio < 0.2:
        preferences['strictness'] = 'Be selective. Only flag the most important issues. This teacher prefers minimal, high-impact feedback.'
    else:
        preferences['strictness'] = 'Balance thoroughness with selectivity. Focus on patterns and high/medium severity issues.'

    # Detect category focus
    if category_edits:
        top_cats = sorted(category_edits.items(), key=lambda x: -x[1])[:2]
        cat_names = [c[0] for c in top_cats]
        preferences['focus_areas'] = f"Pay special attention to: {', '.join(cat_names)}. The teacher frequently corrects these categories."

    # Detect if teacher often deletes items (suggests AI is over-flagging)
    delete_ratio = type_counts.get('delete', 0) / total_items
    if delete_ratio > 0.3:
        preferences['flagging_tendency'] = 'Reduce the number of feedback items. The teacher frequently deletes AI suggestions as unnecessary.'

    return preferences


def update_teacher_preferences(teacher_id, conn):
    """Re-analyze corrections and update stored preferences."""
    prefs = build_preference_profile_from_corrections(teacher_id, conn)
    for key, value in prefs.items():
        set_preference(conn, teacher_id, key, value)
    return prefs


# ---------------------------------------------------------------------------
# Main feedback generation
# ---------------------------------------------------------------------------
def generate_feedback(essay_text, level='intermediate', teacher_id=None, conn=None):
    """
    Generate structured ESL feedback for an essay.
    Returns a list of feedback item dicts.
    """
    client = get_client()

    # Build teacher context from stored preferences
    teacher_context = ""
    if teacher_id and conn:
        prefs = get_all_preferences(conn, teacher_id)
        teacher_context = build_teacher_context(prefs)

    level_descriptions = {
        'beginner': 'The student is a beginner (A1-A2 CEFR). Use very simple language. Focus on basic grammar and vocabulary.',
        'intermediate': 'The student is intermediate (B1-B2 CEFR). Use clear but not overly technical language. Balance grammar with coherence and vocabulary.',
        'advanced': 'The student is advanced (C1-C2 CEFR). You can use linguistic terminology. Focus on nuance, style, cohesion, and sophisticated errors.',
    }

    user_prompt = f"""Student level: {level}
{level_descriptions.get(level, level_descriptions['intermediate'])}
{teacher_context}

Analyze this student essay and provide structured feedback:

---
{essay_text}
---

Return ONLY a JSON array of feedback items. No other text."""

    response = client.chat.completions.create(
        model=Config.MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt}
        ],
        temperature=0.3,
        max_tokens=2000,
    )

    raw = response.choices[0].message.content.strip()

    # Clean up — remove markdown fences if present
    raw = re.sub(r'^```json\s*', '', raw)
    raw = re.sub(r'^```\s*', '', raw)
    raw = re.sub(r'\s*```$', '', raw)

    try:
        items = json.loads(raw)
    except json.JSONDecodeError:
        # Try to extract JSON array from the text
        match = re.search(r'\[.*\]', raw, re.DOTALL)
        if match:
            items = json.loads(match.group())
        else:
            return []

    # Validate and normalize
    valid_categories = {'Grammar', 'Vocabulary', 'Coherence', 'Mechanics', 'Content', 'general'}
    valid_severities = {'high', 'medium', 'low', 'none'}
    normalized = []
    for item in items:
        if 'general_feedback' in item or item.get('category') == 'general':
            normalized.append({
                'error_category': 'general',
                'severity': 'none',
                'original_text': '',
                'corrected_text': '',
                'explanation': item.get('explanation', item.get('general_feedback', '')),
                'suggestion': item.get('suggestion', ''),
            })
        elif item.get('error_category') in valid_categories:
            normalized.append({
                'error_category': item['error_category'],
                'severity': item.get('severity', 'medium') if item.get('severity') in valid_severities else 'medium',
                'original_text': item.get('original_text', ''),
                'corrected_text': item.get('corrected_text', ''),
                'explanation': item.get('explanation', ''),
                'suggestion': item.get('suggestion', ''),
            })

    return normalized


# ---------------------------------------------------------------------------
# Feedback loop — process teacher corrections
# ---------------------------------------------------------------------------
def process_teacher_correction(feedback_id, teacher_id, correction_data, conn):
    """
    Store a teacher correction and update preferences.
    correction_data: dict with any of:
      corrected_explanation, corrected_suggestion, correction_type, reason
    """
    # Get the original feedback item
    row = conn.execute("SELECT * FROM feedback WHERE id = ?", (feedback_id,)).fetchone()
    if not row:
        return False

    # Store the correction
    full_data = {
        'original_explanation': row['explanation'],
        'corrected_explanation': correction_data.get('corrected_explanation', ''),
        'original_suggestion': row['suggestion'],
        'corrected_suggestion': correction_data.get('corrected_suggestion', ''),
        'correction_type': correction_data.get('correction_type', 'edit'),
        'reason': correction_data.get('reason', ''),
    }
    save_correction(conn, feedback_id, teacher_id, full_data)

    # Update the feedback item itself
    update_feedback_item(
        conn, feedback_id,
        explanation=correction_data.get('corrected_explanation'),
        suggestion=correction_data.get('corrected_suggestion'),
        teacher_edited=1
    )

    # Rebuild preferences from full correction history
    update_teacher_preferences(teacher_id, conn)

    return True


def accept_feedback_item(feedback_id, conn):
    update_feedback_item(conn, feedback_id, accepted=1)


def delete_feedback_item(feedback_id, conn):
    update_feedback_item(conn, feedback_id, deleted=1)
