"""Sales orders loaded from uploaded documents.

An uploaded finance or sales file that holds an order table adds its orders to
``sales_orders`` (the tables the reference pack fills), so verified sales reports
cover them; deleting the file removes them. The application role still cannot write
business tables: two SECURITY DEFINER functions do it, and they only ever touch
orders recorded in ``sales_order_uploads`` for the given document of the caller's
tenant. An order number already present (the reference pack's or another file's) is
never overwritten: the file's import is recorded as a conflict and nothing is added.

* ``sales_upload_imports``: one row per document: status (imported / conflict /
  invalid), order count, the period the file covers, and a message.
* ``sales_order_uploads``: which document each uploaded order came from.
* Uploaded orders get one placeholder customer per tenant ("Uploaded file") and the
  region ``UNSPECIFIED``: the order register carries neither.

Revision ID: 0024_uploaded_sales_orders
Revises: 0023_email_pdf_attachments
Create Date: 2026-12-06
"""

from alembic import op

from app.db.roles import app_role_name

revision = "0024_uploaded_sales_orders"
down_revision = "0023_email_pdf_attachments"
branch_labels = None
depends_on = None

SCHEMA = r"""
CREATE TABLE sales_upload_imports (
    tenant_id     uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
    document_id   uuid NOT NULL,
    version       integer NOT NULL,
    status        text NOT NULL CHECK (status IN ('imported', 'conflict', 'invalid')),
    order_count   integer NOT NULL DEFAULT 0 CHECK (order_count >= 0),
    period_start  date,
    period_end    date,
    currency      text,
    message       text,
    imported_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, document_id),
    CHECK (period_start IS NULL OR period_end >= period_start)
);

CREATE TABLE sales_order_uploads (
    tenant_id    uuid NOT NULL,
    order_id     uuid NOT NULL,
    document_id  uuid NOT NULL,
    PRIMARY KEY (tenant_id, order_id),
    FOREIGN KEY (tenant_id, order_id) REFERENCES sales_orders (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, document_id)
        REFERENCES sales_upload_imports (tenant_id, document_id) ON DELETE CASCADE
);
CREATE INDEX sales_order_uploads_document_idx ON sales_order_uploads (tenant_id, document_id);

-- Remove a document's uploaded orders and its import record. Only uploaded orders.
CREATE FUNCTION sales_upload_remove(p_document uuid) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    t uuid := app_current_tenant_id();
    n integer;
BEGIN
    IF t IS NULL THEN
        RAISE EXCEPTION 'no tenant bound';
    END IF;
    DELETE FROM sales_orders o
     USING sales_order_uploads u
     WHERE u.tenant_id = t AND u.document_id = p_document
       AND o.tenant_id = t AND o.id = u.order_id;
    GET DIAGNOSTICS n = ROW_COUNT;
    DELETE FROM sales_upload_imports WHERE tenant_id = t AND document_id = p_document;
    RETURN n;
END $$;

-- Replace a document's uploaded orders with p_orders (a JSON array of objects with
-- id, order_number, order_date, status, subtotal, tax, total). Returns the status.
CREATE FUNCTION sales_upload_replace(
    p_document uuid, p_version integer, p_orders jsonb, p_period_start date,
    p_period_end date, p_currency text
) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    t uuid := app_current_tenant_id();
    customer uuid;
    clash text;
    n integer;
BEGIN
    IF t IS NULL THEN
        RAISE EXCEPTION 'no tenant bound';
    END IF;
    PERFORM sales_upload_remove(p_document);
    SELECT r.order_number INTO clash
      FROM jsonb_to_recordset(p_orders) AS r(order_number text)
      JOIN sales_orders o ON o.tenant_id = t AND o.order_number = r.order_number
     LIMIT 1;
    n := jsonb_array_length(p_orders);
    IF clash IS NOT NULL THEN
        INSERT INTO sales_upload_imports
            (tenant_id, document_id, version, status, order_count, period_start, period_end,
             currency, message)
        VALUES (t, p_document, p_version, 'conflict', 0, p_period_start, p_period_end,
                p_currency, 'Order ' || clash || ' is already in the sales data.');
        RETURN 'conflict';
    END IF;
    customer := md5(t::text || ':uploaded-file-customer')::uuid;
    INSERT INTO sales_customers (tenant_id, id, name, region, country, since_date)
    VALUES (t, customer, 'Uploaded file', 'UNSPECIFIED', 'ZZ', DATE '2000-01-01')
    ON CONFLICT (tenant_id, id) DO NOTHING;
    INSERT INTO sales_upload_imports
        (tenant_id, document_id, version, status, order_count, period_start, period_end,
         currency, message)
    VALUES (t, p_document, p_version, 'imported', n, p_period_start, p_period_end,
            p_currency, NULL);
    INSERT INTO sales_orders
        (tenant_id, id, order_number, customer_id, sales_rep_source_id, order_date, region,
         status, subtotal, tax, total, currency)
    SELECT t, r.id, r.order_number, customer, NULL, r.order_date, 'UNSPECIFIED', r.status,
           r.subtotal, r.tax, r.total, p_currency
      FROM jsonb_to_recordset(p_orders) AS r(
           id uuid, order_number text, order_date date, status text,
           subtotal numeric, tax numeric, total numeric);
    INSERT INTO sales_order_uploads (tenant_id, order_id, document_id)
    SELECT t, r.id, p_document FROM jsonb_to_recordset(p_orders) AS r(id uuid);
    RETURN 'imported';
END $$;

-- Record a file whose order table could not be loaded (nothing is added).
CREATE FUNCTION sales_upload_invalid(p_document uuid, p_version integer, p_message text)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    t uuid := app_current_tenant_id();
BEGIN
    IF t IS NULL THEN
        RAISE EXCEPTION 'no tenant bound';
    END IF;
    PERFORM sales_upload_remove(p_document);
    INSERT INTO sales_upload_imports (tenant_id, document_id, version, status, message)
    VALUES (t, p_document, p_version, 'invalid', left(p_message, 300));
END $$;
"""


def _run(sql: str) -> None:
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def upgrade() -> None:
    app = app_role_name()
    _run(SCHEMA)
    for table in ("sales_upload_imports", "sales_order_uploads"):
        _run(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        _run(
            f"CREATE POLICY tenant_isolation ON {table}"
            " USING (tenant_id = app_current_tenant_id())"
            " WITH CHECK (tenant_id = app_current_tenant_id())"
        )
        _run(f"GRANT SELECT ON {table} TO {app}")
    for fn in (
        "sales_upload_remove(uuid)",
        "sales_upload_replace(uuid, integer, jsonb, date, date, text)",
        "sales_upload_invalid(uuid, integer, text)",
    ):
        _run(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        _run(f"GRANT EXECUTE ON FUNCTION {fn} TO {app}")


def downgrade() -> None:
    _run(
        "DELETE FROM sales_orders o USING sales_order_uploads u"
        " WHERE o.tenant_id = u.tenant_id AND o.id = u.order_id"
    )
    _run("DROP FUNCTION IF EXISTS sales_upload_invalid(uuid, integer, text)")
    _run("DROP FUNCTION IF EXISTS sales_upload_replace(uuid, integer, jsonb, date, date, text)")
    _run("DROP FUNCTION IF EXISTS sales_upload_remove(uuid)")
    _run("DROP TABLE IF EXISTS sales_order_uploads, sales_upload_imports")
