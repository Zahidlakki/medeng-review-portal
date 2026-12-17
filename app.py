import os
from flask import Flask, render_template, jsonify, request
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)

# PostgreSQL connection settings (read from .env file)
def get_db_connection():
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "medeng_question_bank"),
        user=os.getenv("DB_USER", "postgres"),
        password=os.getenv("DB_PASSWORD", ""),
    )

@app.route("/")
def index():
    return render_template("index.html")

# 1. Get all subjects, books, and chapters directly from PostgreSQL (with counts)
@app.route("/api/catalog")
def get_catalog():
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT
                subject,
                book_title,
                chapter_number,
                chapter_name,
                COUNT(*) AS total_mcqs,
                COUNT(*) FILTER (WHERE LOWER(review_status) IN ('verified', 'approved', 'correct')) AS verified_count,
                COUNT(*) FILTER (WHERE LOWER(review_status) IN ('flagged', 'incorrect', 'needs_review')) AS flagged_count
            FROM mcqs
            WHERE chapter_number ~ '^[0-9]+$'
            GROUP BY subject, book_title, chapter_number, chapter_name
            ORDER BY subject, book_title, chapter_number::INTEGER, chapter_name;
        """)
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return jsonify({"ok": True, "data": rows})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

# 2. Get paginated MCQs for a selected subject, book, and chapter + chapter summary counts
@app.route("/api/mcqs")
def get_mcqs():
    subject = request.args.get("subject", "")
    book_title = request.args.get("book_title", "")
    chapter_number = request.args.get("chapter_number", "")
    page = max(int(request.args.get("page", 1)), 1)
    per_page = min(max(int(request.args.get("per_page", 25)), 1), 100)
    offset = (page - 1) * per_page

    if not subject or not book_title or not chapter_number:
        return jsonify({"ok": False, "error": "subject, book_title, and chapter_number are required"}), 400

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute("""
            SELECT
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE LOWER(review_status) IN ('verified', 'approved', 'correct')) AS verified_count,
                COUNT(*) FILTER (WHERE LOWER(review_status) IN ('flagged', 'incorrect', 'needs_review')) AS flagged_count
            FROM mcqs
            WHERE subject = %s AND book_title = %s AND chapter_number = %s;
        """, (subject, book_title, chapter_number))
        stats = cur.fetchone()
        total = stats["total"]

        cur.execute("""
            SELECT
                question_id, subject, book_title, chapter_number, chapter_name,
                topic, difficulty, question_text, option_a, option_b, option_c, option_d,
                correct_option, correct_answer, explanation, source_page,
                question_type, review_status
            FROM mcqs
            WHERE subject = %s AND book_title = %s AND chapter_number = %s
            ORDER BY question_id ASC
            LIMIT %s OFFSET %s;
        """, (subject, book_title, chapter_number, per_page, offset))
        mcqs = cur.fetchall()

        cur.close()
        conn.close()
        return jsonify({
            "ok": True,
            "data": mcqs,
            "stats": {
                "total": total,
                "verified": stats["verified_count"],
                "flagged": stats["flagged_count"],
                "pending": total - stats["verified_count"] - stats["flagged_count"]
            },
            "pagination": {
                "page": page,
                "per_page": per_page,
                "total": total,
                "total_pages": (total + per_page - 1) // per_page
            }
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

# 3. Save a teacher review directly into PostgreSQL
@app.route("/api/review", methods=["POST"])
def save_review():
    payload = request.get_json(force=True)
    question_id = payload.get("question_id")
    status = payload.get("review_status")  # 'Verified', 'Flagged', or 'Pending'
    subject = payload.get("subject")
    book_title = payload.get("book_title")
    chapter_number = payload.get("chapter_number")

    if not question_id or status not in ("Verified", "Flagged", "Pending"):
        return jsonify({"ok": False, "error": "Invalid question_id or review_status"}), 400

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            UPDATE mcqs
            SET review_status = %s
            WHERE question_id = %s
              AND subject = %s
              AND book_title = %s
              AND chapter_number = %s;
        """, (status, question_id, subject, book_title, chapter_number))
        conn.commit()
        updated = cur.rowcount

        # Fetch updated chapter stats immediately
        cur.execute("""
            SELECT
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE LOWER(review_status) IN ('verified', 'approved', 'correct')) AS verified_count,
                COUNT(*) FILTER (WHERE LOWER(review_status) IN ('flagged', 'incorrect', 'needs_review')) AS flagged_count
            FROM mcqs
            WHERE subject = %s AND book_title = %s AND chapter_number = %s;
        """, (subject, book_title, chapter_number))
        stats = cur.fetchone()

        cur.close()
        conn.close()
        return jsonify({
            "ok": True,
            "updated": updated,
            "stats": {
                "total": stats["total"],
                "verified": stats["verified_count"],
                "flagged": stats["flagged_count"],
                "pending": stats["total"] - stats["verified_count"] - stats["flagged_count"]
            }
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

# 4. Get overall database stats (Correct, Flagged, Pending)
@app.route("/api/summary")
def get_summary():
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("""
            SELECT
                COUNT(*) AS total,
                COUNT(*) FILTER (WHERE LOWER(review_status) IN ('verified', 'approved', 'correct')) AS verified_count,
                COUNT(*) FILTER (WHERE LOWER(review_status) IN ('flagged', 'incorrect', 'needs_review')) AS flagged_count
            FROM mcqs
            WHERE chapter_number ~ '^[0-9]+$';
        """)
        row = cur.fetchone()
        cur.close()
        conn.close()
        return jsonify({
            "ok": True,
            "total": row["total"],
            "verified": row["verified_count"],
            "flagged": row["flagged_count"],
            "pending": row["total"] - row["verified_count"] - row["flagged_count"]
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

# 5. Get ALL flagged / false MCQs grouped by Subject -> Chapter (with optional filters)
@app.route("/api/flagged")
def get_flagged():
    subject = request.args.get("subject", "").strip()
    book_title = request.args.get("book_title", "").strip()
    chapter_number = request.args.get("chapter_number", "").strip()

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        where = ["LOWER(review_status) IN ('flagged', 'incorrect', 'needs_review')", "chapter_number ~ '^[0-9]+$'"]
        params = []
        if subject:
            where.append("subject = %s")
            params.append(subject)
        if book_title:
            where.append("book_title = %s")
            params.append(book_title)
        if chapter_number:
            where.append("chapter_number = %s")
            params.append(chapter_number)

        where_sql = " AND ".join(where)

        cur.execute(f"""
            SELECT
                question_id, subject, book_title, chapter_number, chapter_name,
                topic, difficulty, question_text, option_a, option_b, option_c, option_d,
                correct_option, correct_answer, explanation, source_page, review_status
            FROM mcqs
            WHERE {where_sql}
            ORDER BY subject, book_title, chapter_number::INTEGER, question_id
            LIMIT 2000;
        """, tuple(params))
        rows = cur.fetchall()

        cur.execute("""
            SELECT subject, COUNT(*) AS flagged_count
            FROM mcqs
            WHERE LOWER(review_status) IN ('flagged', 'incorrect', 'needs_review')
              AND chapter_number ~ '^[0-9]+$'
            GROUP BY subject
            ORDER BY subject;
        """)
        subject_counts = cur.fetchall()

        cur.close()
        conn.close()
        return jsonify({
            "ok": True,
            "data": rows,
            "subject_counts": subject_counts,
            "total": len(rows)
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
