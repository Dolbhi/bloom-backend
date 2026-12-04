from django.db import migrations


TABLES = {
    "users_user",
    "plants_plant",
    "plants_plantedit",
    "submissions_submission",
    "submissions_submissionreport",
    "moderation_review",
    "moderation_reputationevent",
}


def quote_table(schema_editor, schema, table):
    quote = schema_editor.quote_name
    return f"{quote(schema)}.{quote(table)}"


def on_delete_action(code):
    return {
        "a": "NO ACTION",
        "r": "RESTRICT",
        "c": "CASCADE",
        "n": "SET NULL",
        "d": "SET DEFAULT",
    }[code]


def convert_primary_keys(apps, schema_editor):
    connection = schema_editor.connection
    quote = schema_editor.quote_name

    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT child_ns.nspname, child.relname, constraint_row.conname,
                   child_column.attname, parent_ns.nspname, parent.relname,
                   constraint_row.confdeltype, constraint_row.confupdtype,
                   constraint_row.condeferrable, constraint_row.condeferred
            FROM pg_constraint AS constraint_row
            JOIN pg_class AS child ON child.oid = constraint_row.conrelid
            JOIN pg_namespace AS child_ns ON child_ns.oid = child.relnamespace
            JOIN pg_class AS parent ON parent.oid = constraint_row.confrelid
            JOIN pg_namespace AS parent_ns ON parent_ns.oid = parent.relnamespace
            JOIN LATERAL unnest(constraint_row.conkey, constraint_row.confkey)
                 AS key_columns(child_attnum, parent_attnum) ON TRUE
            JOIN pg_attribute AS child_column
              ON child_column.attrelid = child.oid AND child_column.attnum = key_columns.child_attnum
            JOIN pg_attribute AS parent_column
              ON parent_column.attrelid = parent.oid AND parent_column.attnum = key_columns.parent_attnum
            WHERE constraint_row.contype = 'f'
              AND parent.relname = ANY(%s)
              AND parent_column.attname = 'id'
              AND cardinality(constraint_row.conkey) = 1
            """,
            [list(TABLES)],
        )
        foreign_keys = cursor.fetchall()

        cursor.execute(
            """
            SELECT table_ns.nspname, table_row.relname, constraint_row.conname
            FROM pg_constraint AS constraint_row
            JOIN pg_class AS table_row ON table_row.oid = constraint_row.conrelid
            JOIN pg_namespace AS table_ns ON table_ns.oid = table_row.relnamespace
            WHERE constraint_row.contype = 'p'
              AND table_row.relname = ANY(%s)
            """,
            [list(TABLES)],
        )
        primary_keys = cursor.fetchall()

        existing_tables = set(connection.introspection.table_names(cursor))
        missing_tables = TABLES - existing_tables
        if missing_tables:
            raise RuntimeError(f"UUID primary-key migration is missing tables: {sorted(missing_tables)}")

        for table in sorted(TABLES):
            cursor.execute(
                f"ALTER TABLE {quote_table(schema_editor, 'public', table)} "
                f"ADD COLUMN {quote('__uuid_new_id')} uuid NOT NULL DEFAULT gen_random_uuid()"
            )

        for (
            child_schema,
            child_table,
            constraint_name,
            child_column,
            parent_schema,
            parent_table,
            delete_action,
            update_action,
            deferrable,
            initially_deferred,
        ) in foreign_keys:
            child = quote_table(schema_editor, child_schema, child_table)
            parent = quote_table(schema_editor, parent_schema, parent_table)
            shadow_column = f"__uuid_{child_column}"
            cursor.execute(f"ALTER TABLE {child} ADD COLUMN {quote(shadow_column)} uuid")
            cursor.execute(
                f"UPDATE {child} AS child_row "
                f"SET {quote(shadow_column)} = parent_row.{quote('__uuid_new_id')} "
                f"FROM {parent} AS parent_row "
                f"WHERE child_row.{quote(child_column)} = parent_row.{quote('id')}"
            )
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

        for child_schema, child_table, constraint_name, *_ in foreign_keys:
            child = quote_table(schema_editor, child_schema, child_table)
            cursor.execute(
                f"ALTER TABLE {child} DROP CONSTRAINT {quote(constraint_name)}"
            )

        for schema, table, constraint_name in primary_keys:
            qualified_table = quote_table(schema_editor, schema, table)
            cursor.execute(
                f"ALTER TABLE {qualified_table} DROP CONSTRAINT {quote(constraint_name)}"
            )

        for table in sorted(TABLES):
            qualified_table = quote_table(schema_editor, "public", table)
            # Keep each old primary-key value so existing IDs remain auditable.
            cursor.execute(
                f"ALTER TABLE {qualified_table} RENAME COLUMN {quote('id')} TO {quote('legacy_id')}"
            )
            cursor.execute(
                f"ALTER TABLE {qualified_table} RENAME COLUMN {quote('__uuid_new_id')} TO {quote('id')}"
            )
            cursor.execute(
                f"ALTER TABLE {qualified_table} "
                f"ADD PRIMARY KEY ({quote('id')})"
            )

        for (
            child_schema,
            child_table,
            constraint_name,
            child_column,
            parent_schema,
            parent_table,
            delete_action,
            update_action,
            deferrable,
            initially_deferred,
        ) in foreign_keys:
            child = quote_table(schema_editor, child_schema, child_table)
            parent = quote_table(schema_editor, parent_schema, parent_table)
            shadow_column = f"__uuid_{child_column}"
            cursor.execute(
                f"ALTER TABLE {child} ALTER COLUMN {quote(child_column)} "
                f"TYPE uuid USING {quote(shadow_column)}"
            )
            cursor.execute(
                f"ALTER TABLE {child} DROP COLUMN {quote(shadow_column)}"
            )
            timing = (
                "DEFERRABLE INITIALLY DEFERRED"
                if deferrable and initially_deferred
                else "DEFERRABLE INITIALLY IMMEDIATE"
                if deferrable
                else "NOT DEFERRABLE"
            )
            cursor.execute(
                f"ALTER TABLE {child} ADD CONSTRAINT {quote(constraint_name)} "
                f"FOREIGN KEY ({quote(child_column)}) REFERENCES {parent} ({quote('id')}) "
                f"ON DELETE {on_delete_action(delete_action)} "
                f"ON UPDATE {on_delete_action(update_action)} {timing}"
            )


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("admin", "0003_logentry_add_action_flag_choices"),
        ("moderation", "0003_submission_takedown_reputation"),
        ("plants", "0002_initial"),
        ("submissions", "0005_remove_pending_submission_state"),
        ("token_blacklist", "0013_alter_blacklistedtoken_options_and_more"),
        ("users", "0003_user_reviewer_disabled"),
    ]

    operations = [
        migrations.RunPython(convert_primary_keys),
    ]
