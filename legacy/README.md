# Legacy AI server (archived)

`ai_server.py` is the pre-DSH LING OS AI engine. It is **not** the default and
is not started by `lingos_linux` unless `LINGOS_AI_ENGINE=legacy`.

Default AI path: DSH SDK via `services/lingos_web/dsh_gateway.py`.
To run the legacy engine for a rollback, set `LINGOS_AI_ENGINE=legacy` and
install/copy this file to `/LINGOS/bin/ai_server.py` plus its Python modules.
