# ESL Smart Writing Feedback Tool

An AI-powered writing feedback tool built specifically for ESL teachers. Students submit essays, the AI generates structured pedagogical feedback, and teachers review/edit/accept/delete items. **The feedback loop learns your teaching style over time.**

## How It Works

1. **Student** pastes their essay on the submission page
2. **AI** analyzes the writing and generates structured feedback categorized by:
   - Grammar, Vocabulary, Coherence, Mechanics, Content
   - Each item includes: original text, correction, explanation, suggestion
3. **Teacher** reviews each feedback item:
   - ✅ **Accept** — looks good, send to student
   - ✏️ **Edit** — tweak the explanation or suggestion
   - 🗑️ **Delete** — this feedback is wrong or unnecessary
4. **The system learns** from your edits:
   - Prefers brief or detailed explanations?
   - Strict or lenient on what counts as an error?
   - Focuses on grammar over vocabulary?
   - Deletes many suggestions (AI is over-flagging)?

## Setup

```bash
cd esl-feedback-tool
pip install -r requirements.txt
```

### Configuration

Edit `.env` with your API credentials:

```env
OPENAI_API_KEY=sk-your-key-here
OPENAI_BASE_URL=https://api.openai.com/v1   # or your custom endpoint
MODEL=gpt-4o-mini
```

### Run

```bash
python3 app.py
```

Then open `http://localhost:5000` in your browser.

- **Student page**: `http://localhost:5000/`
- **Teacher dashboard**: `http://localhost:5000/teacher?teacher_id=1`

## Project Structure

```
esl-feedback-tool/
├── app.py              # Flask application & routes
├── engine.py           # LLM feedback generation + preference learning
├── database.py         # SQLite data layer
├── config.py           # Configuration from .env
├── requirements.txt    # Python dependencies
├── templates/
│   ├── base.html        # Layout template
│   ├── submit.html      # Student essay submission
│   ├── dashboard.html   # Teacher essay list + preferences
│   └── review.html      # Feedback review & correction page
├── static/css/
│   └── style.css        # All styles
└── data/
    └── feedback.db      # SQLite database (auto-created)
```

## The Feedback Loop (How AI Gets Better)

Every time you edit, accept, or delete a feedback item, the system:

1. Stores the correction in the `corrections` table
2. Re-analyzes your full correction history
3. Detects patterns:
   - **Explanation style**: brief vs detailed
   - **Strictness**: comprehensive vs selective flagging
   - **Focus areas**: which categories you care about most
   - **Flagging tendency**: whether you often delete AI suggestions
4. Stores these as preferences
5. Next essay generation includes these preferences in the LLM prompt

After 10-20 corrections, the AI adapts noticeably to your style.

## Tech Stack

- **Backend**: Python 3.11, Flask
- **AI**: OpenAI-compatible API (GPT-4o-mini default, configurable)
- **Database**: SQLite (zero config, stores everything locally)
- **Frontend**: Vanilla HTML/CSS/JS (no build step)
