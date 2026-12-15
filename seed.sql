-- Демонстрационные данные. Скрипт можно выполнять повторно без дублирования примеров.
BEGIN;

INSERT INTO book_copies (inventory_no, title, author, publication_year)
VALUES
    ('INV-001', 'Преступление и наказание', 'Ф. М. Достоевский', 1866),
    ('INV-002', 'Мастер и Маргарита', 'М. А. Булгаков', 1967),
    ('INV-003', 'Капитанская дочка', 'А. С. Пушкин', 1836),
    ('INV-004', 'Война и мир. Том 1', 'Л. Н. Толстой', 1869)
ON CONFLICT (inventory_no) DO NOTHING;

INSERT INTO readers (full_name, group_name, email, phone)
VALUES
    ('Анна Смирнова', 'ИС-21', 'anna.smirnova@example.test', '+7 900 100-20-30'),
    ('Павел Соколов', 'ИС-22', 'pavel.sokolov@example.test', '+7 900 200-30-40'),
    ('Мария Иванова', 'БД-11', 'maria.ivanova@example.test', NULL)
ON CONFLICT (email) DO NOTHING;

-- Активная выдача: INV-001 находится у Анны.
INSERT INTO loans (copy_id, reader_id, issued_at)
SELECT c.id, r.id, DATE '2026-12-03'
FROM book_copies AS c
JOIN readers AS r ON r.email = 'anna.smirnova@example.test'
WHERE c.inventory_no = 'INV-001'
  AND NOT EXISTS (
      SELECT 1 FROM loans AS l
      WHERE l.copy_id = c.id AND l.reader_id = r.id
        AND l.issued_at = DATE '2026-12-03'
  );

-- Завершённая выдача: INV-002 возвращён Павлом, запись остаётся в истории.
INSERT INTO loans (copy_id, reader_id, issued_at, returned_at)
SELECT c.id, r.id, DATE '2026-10-06', DATE '2026-10-20'
FROM book_copies AS c
JOIN readers AS r ON r.email = 'pavel.sokolov@example.test'
WHERE c.inventory_no = 'INV-002'
  AND NOT EXISTS (
      SELECT 1 FROM loans AS l
      WHERE l.copy_id = c.id AND l.reader_id = r.id
        AND l.issued_at = DATE '2026-10-06'
  );

COMMIT;
