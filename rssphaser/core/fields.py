from django.db import models


class ExactCharField(models.CharField):
    """A CharField the database compares byte for byte.

    Uniqueness in RSSPhaser never depends on a database collation: the application stores a
    normalized key (NFKC + case folding) and the database must treat two different keys as
    different. MariaDB's default collations are accent-insensitive ("jose" == "josé"), so on
    MariaDB this column is created with utf8mb4_bin. Use it for every name or term key column.
    """

    def db_parameters(self, connection):
        params = super().db_parameters(connection)
        if connection.vendor == "mysql":
            params["collation"] = "utf8mb4_bin"
        return params
