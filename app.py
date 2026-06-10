"""
ESL Smart Writing Feedback Tool — Flask Application

Routes:
  GET  /                     -> Student submission page
  POST /submit               -> Student submits essay
  GET  /teacher              -> Teacher dashboard (list of essays)
  GET  /review/<essay_id>    -> Review page for one essay's feedback
  POST /feedback/<id>/edit   -> Teacher edits a feedback item
  POST /feedback/<id>/accept -> Teacher accepts a feedback item
  POST /feedback/<id>/delete -> Teacher deletes a feedback item
  GET  /preferences          -> View learned teacher preferences
  GET  /api/essay/<id>/feedback -> JSON API for feedback on an essay
"""
import json
from flask import Flask, render_template, request, redirect, url_for, jsonify, session, flash
from config import Config
from database import (
    init_db, get_db, create_teacher, create_essay,
    get_essay, get_teacher_essays, get_feedback_for_essay,
    get_all_preferences
)
from engine import generate_feedback, process_teacher_correction, accept_feedback_item, delete_feedback_item

app = Flask(__name__)
app.config.from_object(Config)


@app.before_request
def ensure_db():
    init_db()


# ---------------------------------------------------------------------------
# Student-facing routes
# ---------------------------------------------------------------------------
@app.route('/')
def index():
    return render_template('submit.html')


@app.route('/submit', methods=['POST'])
def submit():
    content = request.form.get('content', '').strip()
    student_name = request.form.get('student_name', '').strip()
    title = request.form.get('title', 'Untitled').strip()
    level = request.form.get('level', 'intermediate').strip()
    teacher_id = request.form.get('teacher_id', '1').strip()

    if not content:
        flash('Please write something before submitting.', 'error')
        return redirect(url_for('index'))

    if len(content) < 20:
        flash('Essay is too short. Please write at least 20 characters.', 'error')
        return redirect(url_for('index'))

    conn = get_db()
    essay = create_essay(conn, int(teacher_id), content, student_name, title, level)

    # Generate AI feedback
    try:
        feedback_items = generate_feedback(content, level, int(teacher_id), conn)
        if feedback_items:
            from database import save_feedback
            save_feedback(conn, essay['id'], feedback_items)
        flash(f'Essay submitted! Generated {len(feedback_items)} feedback items.', 'success')
    except Exception as e:
        flash(f'Essay submitted but feedback generation failed: {str(e)}', 'warning')

    return redirect(url_for('review_essay', essay_id=essay['id']))


# ---------------------------------------------------------------------------
# Teacher-facing routes
# ---------------------------------------------------------------------------
@app.route('/teacher')
def teacher_dashboard():
    teacher_id = request.args.get('teacher_id', 1, type=int)
    conn = get_db()
    essays = get_teacher_essays(conn, teacher_id)
    prefs = get_all_preferences(conn, teacher_id)
    return render_template('dashboard.html', essays=essays, preferences=prefs, teacher_id=teacher_id)


@app.route('/review/<int:essay_id>')
def review_essay(essay_id):
    teacher_id = request.args.get('teacher_id', 1, type=int)
    conn = get_db()
    essay = get_essay(conn, essay_id)
    if not essay:
        flash('Essay not found.', 'error')
        return redirect(url_for('teacher_dashboard'))

    feedback = get_feedback_for_essay(conn, essay_id)
    return render_template('review.html', essay=essay, feedback=feedback, teacher_id=teacher_id)


@app.route('/feedback/<int:feedback_id>/edit', methods=['POST'])
def edit_feedback(feedback_id):
    """Teacher edits a feedback item — this is the core feedback loop."""
    teacher_id = request.form.get('teacher_id', 1, type=int)
    corrected_explanation = request.form.get('corrected_explanation', '').strip()
    corrected_suggestion = request.form.get('corrected_suggestion', '').strip()
    correction_type = request.form.get('correction_type', 'edit')

    conn = get_db()
    process_teacher_correction(feedback_id, teacher_id, {
        'corrected_explanation': corrected_explanation,
        'corrected_suggestion': corrected_suggestion,
        'correction_type': correction_type,
        'reason': 'Teacher manual edit',
    }, conn)

    essay_id = request.form.get('essay_id', type=int)
    return redirect(url_for('review_essay', essay_id=essay_id, teacher_id=teacher_id))


@app.route('/feedback/<int:feedback_id>/accept', methods=['POST'])
def accept_feedback(feedback_id):
    teacher_id = request.form.get('teacher_id', 1, type=int)
    essay_id = request.form.get('essay_id', type=int)
    conn = get_db()
    accept_feedback_item(feedback_id, conn)
    return redirect(url_for('review_essay', essay_id=essay_id, teacher_id=teacher_id))


@app.route('/feedback/<int:feedback_id>/delete', methods=['POST'])
def remove_feedback(feedback_id):
    teacher_id = request.form.get('teacher_id', 1, type=int)
    essay_id = request.form.get('essay_id', type=int)
    conn = get_db()
    delete_feedback_item(feedback_id, conn)
    # A deletion is also a signal — store as correction for preference learning
    from database import save_correction
    row = conn.execute("SELECT * FROM feedback WHERE id = ?", (feedback_id,)).fetchone()
    if row:
        save_correction(conn, feedback_id, teacher_id, {
            'original_explanation': row['explanation'],
            'corrected_explanation': '',
            'original_suggestion': row['suggestion'],
            'corrected_suggestion': '',
            'correction_type': 'delete',
            'reason': 'Teacher deleted — likely unnecessary',
        })
        from engine import update_teacher_preferences
        update_teacher_preferences(teacher_id, conn)
    return redirect(url_for('review_essay', essay_id=essay_id, teacher_id=teacher_id))


# ---------------------------------------------------------------------------
# API routes
# ---------------------------------------------------------------------------
@app.route('/api/essay/<int:essay_id>/feedback')
def api_feedback(essay_id):
    conn = get_db()
    feedback = get_feedback_for_essay(conn, essay_id)
    return jsonify([dict(f) for f in feedback])


@app.route('/api/preferences/<int:teacher_id>')
def api_preferences(teacher_id):
    conn = get_db()
    prefs = get_all_preferences(conn, teacher_id)
    return jsonify(prefs)


if __name__ == '__main__':
    init_db()
    # Auto-create a default teacher for testing
    conn = get_db()
    existing = conn.execute("SELECT * FROM teachers WHERE id = 1").fetchone()
    if not existing:
        create_teacher(conn, 'Default Teacher', 'teacher@example.com')
        print("Created default teacher (id=1)")

    app.run(debug=True, host='0.0.0.0', port=5000)
