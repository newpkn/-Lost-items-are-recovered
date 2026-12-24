import json
import os
from pathlib import Path

import grt


def connect_project():
    root = Path("C:\\Users\\HP\\Desktop\\นิสิต\\Project\\Lost-and-found-web-app")
    result = root / "_workbench_result.json"
    metadata = {"stage": "connection setup", "pid": os.getpid()}
    try:
        manager = grt.root.wb.rdbmsMgmt
        profile_name = "Lost-and-found-web-app"
        existing = [c for c in manager.storedConns if c.name == profile_name]
        data = {"userName": "lost_app", "hostName": "127.0.0.1", "port": 3307, "schema": "lost_and_found"}
        if existing:
            if len(existing) != 1 or not all(existing[0].parameterValues.get(k) == v for k, v in data.items()):
                raise ValueError("Profile conflict")
            profile = existing[0]
        else:
            profile = grt.classes.db_mgmt_Connection()
            profile.owner = manager
            profile.driver = next(d for r in manager.rdbms for d in r.drivers if d.name == "MysqlNative")
            profile.name = profile_name
            identifier = profile.driver.hostIdentifierTemplate
            for k, v in data.items():
                profile.parameterValues[k] = v
                identifier = identifier.replace("%" + k + "%", str(v))
            profile.hostIdentifier = identifier

        metadata["stage"] = "workbench connection"
        mysql = grt.modules.DbMySQLQuery
        conn = mysql.openConnectionP(profile, next(
            s.split("=", 1)[1] for s in (root / ".env").read_text(encoding="utf-8").splitlines()
            if s.startswith("MYSQL_PASSWORD=")
        ))
        if conn < 0:
            metadata["mysql_code"] = mysql.lastErrorCode()
            raise RuntimeError("Connection unavailable")
        try:
            metadata["stage"] = "select database"
            mysql.execute(conn, "USE lost_and_found")
            res = mysql.executeQuery(conn, "SELECT DATABASE() AS db_name, VERSION() AS server_version, @@server_uuid AS server_id")
            if res < 0:
                raise RuntimeError("No query result")
            try:
                mysql.resultFirstRow(res)
                for key in ("db_name", "server_version", "server_id"):
                    metadata[key] = mysql.resultFieldStringValueByName(res, key)
            finally:
                mysql.closeResult(res)
        finally:
            mysql.closeConnection(conn)
        if metadata["db_name"] != "lost_and_found":
            raise RuntimeError("Unexpected schema")
        metadata["stage"] = "save profile"
        if not existing:
            manager.storedConns.append(profile)
        grt.modules.Workbench.saveConnections()
        metadata["stage"] = "refresh home"
        grt.modules.Workbench.refreshHomeConnections()
        metadata["stage"] = "complete"
    except Exception as err:
        metadata["exception"] = type(err).__name__
        if isinstance(err, (AttributeError, TypeError, NameError)):
            metadata["info"] = str(err)[:120]
    finally:
        result.write_text(json.dumps(metadata), encoding="utf-8")


connect_project()
