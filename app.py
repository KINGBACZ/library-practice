"""Локальное веб-приложение для учёта выдачи книг в библиотеке колледжа."""

from __future__ import annotations

import os
from datetime import date

import psycopg
from dotenv import load_dotenv
from flask import Flask, abort, flash, g, redirect, render_template, request, url_for
from psycopg.rows import dict_row

load_dotenv()


class DatabaseNotConfigured(Exception):
    """Понятная ошибка, если не задан адрес PostgreSQL."""


app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY", "local-development-only-change-this"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)


def get_db() -> psycopg.Connection:
    """Создаёт одно соединение с PostgreSQL на время текущего запроса."""
    if "db" not in g:
        database_url = os.getenv("DATABASE_URL")
        if not database_url:
            raise DatabaseNotConfigured
        g.db = psycopg.connect(
            database_url,
            row_factory=dict_row,
            autocommit=True,
            connect_timeout=5,
        )
    return g.db


@app.teardown_appcontext
def close_db(_error: BaseException | None = None) -> None:
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


@app.errorhandler(DatabaseNotConfigured)
def database_not_configured(_error: DatabaseNotConfigured):
    return (
        render_template(
            "error.html",
            message="Не задан адрес подключения к PostgreSQL.",
            detail="Скопируйте .env.example в .env, заполните DATABASE_URL и перезапустите приложение.",
        ),
        503,
    )


@app.errorhandler(psycopg.OperationalError)
def database_unavailable(error: psycopg.OperationalError):
    app.logger.warning("PostgreSQL connection failed: %s", error)
    return (
        render_template(
            "error.html",
            message="Не удалось подключиться к PostgreSQL.",
            detail="Проверьте, что сервер базы данных запущен, а DATABASE_URL в .env указан верно.",
        ),
        503,
    )


@app.errorhandler(psycopg.Error)
def database_error(error: psycopg.Error):
    app.logger.exception("Database error")
    return (
        render_template(
            "error.html",
            message="Ошибка при работе с базой данных.",
            detail="Проверьте, что выполнен schema.sql и структура базы данных соответствует проекту. Подробности записаны в журнал приложения.",
        ),
        500,
    )


@app.errorhandler(404)
def page_not_found(_error):
    return (
        render_template(
            "error.html",
            message="Страница не найдена.",
            detail="Проверьте адрес или воспользуйтесь меню приложения.",
        ),
        404,
    )


def _text(name: str) -> str:
    return request.form.get(name, "").strip()


def _optional_text(name: str) -> str | None:
    value = _text(name)
    return value or None


def _parse_publication_year(raw_value: str) -> tuple[int | None, str | None]:
    if not raw_value:
        return None, None
    try:
        year = int(raw_value)
    except ValueError:
        return None, "Год издания должен быть целым числом."
    if not 1000 <= year <= 2100:
        return None, "Укажите год издания от 1000 до 2100 или оставьте поле пустым."
    return year, None


def _available_copies():
    return get_db().execute(
        """
        SELECT c.id, c.inventory_no, c.title, c.author
        FROM book_copies AS c
        WHERE NOT EXISTS (
            SELECT 1
            FROM loans AS l
            WHERE l.copy_id = c.id AND l.returned_at IS NULL
        )
        ORDER BY lower(c.title), c.inventory_no
        """
    ).fetchall()


def _all_readers():
    return get_db().execute(
        "SELECT id, full_name, group_name FROM readers ORDER BY lower(full_name), id"
    ).fetchall()


@app.get("/")
def index():
    return redirect(url_for("loans_page"))


@app.get("/copies")
def copies_page():
    copies = get_db().execute(
        """
        SELECT c.id, c.inventory_no, c.title, c.author, c.publication_year,
               (active.id IS NOT NULL) AS is_loaned
        FROM book_copies AS c
        LEFT JOIN loans AS active
          ON active.copy_id = c.id AND active.returned_at IS NULL
        ORDER BY lower(c.title), c.inventory_no
        """
    ).fetchall()
    return render_template("copies.html", copies=copies)


@app.route("/copies/new", methods=["GET", "POST"])
def new_copy():
    if request.method == "GET":
        return render_template("copy_form.html", copy=None, error=None)

    inventory_no = _text("inventory_no")
    title = _text("title")
    author = _text("author")
    publication_year, year_error = _parse_publication_year(_text("publication_year"))

    error = None
    if not inventory_no or not title or not author:
        error = "Заполните инвентарный номер, название и автора."
    elif year_error:
        error = year_error

    if error:
        return render_template("copy_form.html", copy=None, error=error), 400

    try:
        get_db().execute(
            """
            INSERT INTO book_copies (inventory_no, title, author, publication_year)
            VALUES (%s, %s, %s, %s)
            """,
            (inventory_no, title, author, publication_year),
        )
    except psycopg.errors.UniqueViolation:
        return (
            render_template(
                "copy_form.html",
                copy=None,
                error="Такой инвентарный номер уже зарегистрирован.",
            ),
            400,
        )

    flash("Экземпляр книги добавлен.", "success")
    return redirect(url_for("copies_page"))


@app.route("/copies/<int:copy_id>/edit", methods=["GET", "POST"])
def edit_copy(copy_id: int):
    db = get_db()
    copy = db.execute(
        "SELECT id, inventory_no, title, author, publication_year FROM book_copies WHERE id = %s",
        (copy_id,),
    ).fetchone()
    if copy is None:
        abort(404)

    if request.method == "GET":
        return render_template("copy_form.html", copy=copy, error=None)

    inventory_no = _text("inventory_no")
    title = _text("title")
    author = _text("author")
    publication_year, year_error = _parse_publication_year(_text("publication_year"))

    error = None
    if not inventory_no or not title or not author:
        error = "Заполните инвентарный номер, название и автора."
    elif year_error:
        error = year_error

    if error:
        return render_template("copy_form.html", copy=copy, error=error), 400

    try:
        db.execute(
            """
            UPDATE book_copies
            SET inventory_no = %s, title = %s, author = %s, publication_year = %s
            WHERE id = %s
            """,
            (inventory_no, title, author, publication_year, copy_id),
        )
    except psycopg.errors.UniqueViolation:
        return (
            render_template(
                "copy_form.html",
                copy=copy,
                error="Этот инвентарный номер уже используется другим экземпляром.",
            ),
            400,
        )

    flash("Данные экземпляра обновлены.", "success")
    return redirect(url_for("copies_page"))


@app.post("/copies/<int:copy_id>/delete")
def delete_copy(copy_id: int):
    try:
        deleted = get_db().execute(
            "DELETE FROM book_copies WHERE id = %s RETURNING id", (copy_id,)
        ).fetchone()
    except psycopg.errors.ForeignKeyViolation:
        flash(
            "Нельзя удалить экземпляр: с ним связана выдача. История (в том числе завершённая) сохраняется.",
            "error",
        )
    else:
        if deleted:
            flash("Экземпляр книги удалён.", "success")
        else:
            flash("Экземпляр не найден.", "error")
    return redirect(url_for("copies_page"))


@app.get("/readers")
def readers_page():
    readers = get_db().execute(
        """
        SELECT id, full_name, group_name, email, phone
        FROM readers
        ORDER BY lower(full_name), id
        """
    ).fetchall()
    return render_template("readers.html", readers=readers)


@app.route("/readers/new", methods=["GET", "POST"])
def new_reader():
    if request.method == "GET":
        return render_template("reader_form.html", reader=None, error=None)

    full_name = _text("full_name")
    group_name = _optional_text("group_name")
    email = _optional_text("email")
    phone = _optional_text("phone")

    if not full_name:
        return (
            render_template(
                "reader_form.html", reader=None, error="Укажите имя и фамилию читателя."
            ),
            400,
        )

    try:
        get_db().execute(
            """
            INSERT INTO readers (full_name, group_name, email, phone)
            VALUES (%s, %s, %s, %s)
            """,
            (full_name, group_name, email, phone),
        )
    except psycopg.errors.UniqueViolation:
        return (
            render_template(
                "reader_form.html",
                reader=None,
                error="Читатель с таким адресом электронной почты уже существует.",
            ),
            400,
        )

    flash("Читатель добавлен.", "success")
    return redirect(url_for("readers_page"))


@app.route("/readers/<int:reader_id>/edit", methods=["GET", "POST"])
def edit_reader(reader_id: int):
    db = get_db()
    reader = db.execute(
        "SELECT id, full_name, group_name, email, phone FROM readers WHERE id = %s",
        (reader_id,),
    ).fetchone()
    if reader is None:
        abort(404)

    if request.method == "GET":
        return render_template("reader_form.html", reader=reader, error=None)

    full_name = _text("full_name")
    group_name = _optional_text("group_name")
    email = _optional_text("email")
    phone = _optional_text("phone")

    if not full_name:
        return (
            render_template(
                "reader_form.html", reader=reader, error="Укажите имя и фамилию читателя."
            ),
            400,
        )

    try:
        db.execute(
            """
            UPDATE readers
            SET full_name = %s, group_name = %s, email = %s, phone = %s
            WHERE id = %s
            """,
            (full_name, group_name, email, phone, reader_id),
        )
    except psycopg.errors.UniqueViolation:
        return (
            render_template(
                "reader_form.html",
                reader=reader,
                error="Этот адрес электронной почты уже используется другим читателем.",
            ),
            400,
        )

    flash("Данные читателя обновлены.", "success")
    return redirect(url_for("readers_page"))


@app.post("/readers/<int:reader_id>/delete")
def delete_reader(reader_id: int):
    try:
        deleted = get_db().execute(
            "DELETE FROM readers WHERE id = %s RETURNING id", (reader_id,)
        ).fetchone()
    except psycopg.errors.ForeignKeyViolation:
        flash(
            "Нельзя удалить читателя: с ним связана выдача. История (в том числе завершённая) сохраняется.",
            "error",
        )
    else:
        if deleted:
            flash("Читатель удалён.", "success")
        else:
            flash("Читатель не найден.", "error")
    return redirect(url_for("readers_page"))


@app.get("/loans")
def loans_page():
    active_only = request.args.get("active") == "1"
    base_query = """
        SELECT l.id, c.title, c.inventory_no, r.full_name,
               l.issued_at, l.returned_at
        FROM loans AS l
        JOIN book_copies AS c ON c.id = l.copy_id
        JOIN readers AS r ON r.id = l.reader_id
    """
    if active_only:
        query = base_query + " WHERE l.returned_at IS NULL ORDER BY l.issued_at DESC, l.id DESC"
    else:
        query = base_query + " ORDER BY l.issued_at DESC, l.id DESC"

    loans = get_db().execute(query).fetchall()
    return render_template("loans.html", loans=loans, active_only=active_only)


@app.route("/loans/new", methods=["GET", "POST"])
def new_loan():
    if request.method == "GET":
        return render_template(
            "loan_form.html",
            copies=_available_copies(),
            readers=_all_readers(),
            error=None,
            today=date.today().isoformat(),
        )

    try:
        copy_id = int(request.form.get("copy_id", ""))
        reader_id = int(request.form.get("reader_id", ""))
    except ValueError:
        return _render_loan_form("Выберите экземпляр книги и читателя.", status=400)

    raw_issued_at = request.form.get("issued_at", "").strip()
    try:
        issued_at = date.fromisoformat(raw_issued_at) if raw_issued_at else date.today()
    except ValueError:
        return _render_loan_form("Укажите корректную дату выдачи.", status=400)

    if issued_at > date.today():
        return _render_loan_form("Дата выдачи не может быть в будущем.", status=400)

    db = get_db()
    error = None
    try:
        # Блокировка строки экземпляра предотвращает одновременную выдачу одной книги.
        # Частичный уникальный индекс в PostgreSQL дополнительно защищает целостность данных.
        with db.transaction():
            copy = db.execute(
                "SELECT id FROM book_copies WHERE id = %s FOR UPDATE", (copy_id,)
            ).fetchone()
            reader = db.execute(
                "SELECT id FROM readers WHERE id = %s", (reader_id,)
            ).fetchone()

            if copy is None:
                error = "Выбранный экземпляр книги не найден."
            elif reader is None:
                error = "Выбранный читатель не найден."
            else:
                active_loan = db.execute(
                    "SELECT id FROM loans WHERE copy_id = %s AND returned_at IS NULL",
                    (copy_id,),
                ).fetchone()
                if active_loan:
                    error = "Этот экземпляр уже выдан и ещё не возвращён."
                else:
                    db.execute(
                        """
                        INSERT INTO loans (copy_id, reader_id, issued_at)
                        VALUES (%s, %s, %s)
                        """,
                        (copy_id, reader_id, issued_at),
                    )
    except psycopg.errors.UniqueViolation:
        error = "Этот экземпляр уже выдан и ещё не возвращён."

    if error:
        return _render_loan_form(error, status=400)

    flash("Выдача оформлена.", "success")
    return redirect(url_for("loans_page", active="1"))


def _render_loan_form(error: str, status: int = 400):
    return (
        render_template(
            "loan_form.html",
            copies=_available_copies(),
            readers=_all_readers(),
            error=error,
            today=date.today().isoformat(),
        ),
        status,
    )


@app.post("/loans/<int:loan_id>/return")
def return_loan(loan_id: int):
    db = get_db()
    updated = db.execute(
        """
        UPDATE loans
        SET returned_at = CURRENT_DATE
        WHERE id = %s AND returned_at IS NULL AND issued_at <= CURRENT_DATE
        RETURNING id
        """,
        (loan_id,),
    ).fetchone()

    if updated:
        flash("Возврат оформлен. Запись сохранена в истории выдач.", "success")
    else:
        loan = db.execute(
            "SELECT returned_at, issued_at FROM loans WHERE id = %s", (loan_id,)
        ).fetchone()
        if loan is None:
            flash("Выдача не найдена.", "error")
        elif loan["returned_at"] is not None:
            flash("Эта книга уже была возвращена.", "error")
        else:
            flash("Нельзя оформить возврат раньше даты выдачи.", "error")

    return redirect(url_for("loans_page", active="1"))


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", "5000")),
        debug=os.getenv("FLASK_DEBUG", "0") == "1",
    )
