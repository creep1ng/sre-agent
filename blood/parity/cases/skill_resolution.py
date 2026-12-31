DEMO, AGENT = ENV["DEMO_HUMAN_API_KEY"], ENV["INCIDENT_HARNESS_API_KEY"]
ASKED = {"X-Request-ID": "0B8F7F0E-3f0b-4a53-9f0b-6a0d5f1f2a11"}
# name: (status of its entry, whether the caller is granted it, what it depends on)
SKILLS = {
    "root-skill": ("active", True, ["leaf-one", "leaf-two"]), "leaf-one": ("active", True, []), "leaf-two": ("active", True, []),
    "sleeps": ("inactive", True, []), "not-granted": ("active", False, []), "on-ungranted": ("active", True, ["leaf-one", "not-granted"]),
    "on-sleeping": ("active", True, ["sleeps"]), "on-missing": ("active", True, ["no-such-skill"]), "on-nested": ("active", True, ["leaf-one", "root-skill"]),
    "on-unstored": ("active", True, ["unstored"]), "unstored": ("active", True, None),
}
SETUP_SQL = ""
for name, (status, granted, needs) in SKILLS.items():
    pinned = ",".join(f'{{"skill_id": "{n}", "version": "1.0.0"}}' for n in needs or [])
    SETUP_SQL += f"""INSERT INTO resources (resource_type, resource_id, status, owner_id, source, source_ref, display_name, visibility, description, tags)
      VALUES ('skill', '{name}@1.0.0', '{status}', 'owner-one', 'skill', '{name}@1.0.0', 'S', 'private', '', '[]');"""
    if granted:
        SETUP_SQL += f"INSERT INTO grants VALUES ('grant-{name}', 'incident-harness', 'invoke', 'skill', '{name}@1.0.0', 'allow', 'active', now());"
    if needs is not None:
        SETUP_SQL += f"""INSERT INTO skill_versions VALUES ('{name}', '1.0.0', 'skill', '{name}@1.0.0', 'owner-one',
          '{{"display_name": "{name}", "description": "ñ", "instructions": "do", "dependencies": [{pinned}]}}', repeat('a', 64), '2026-01-01T00:00:00.5Z');"""


def get(path, who=AGENT, headers=ASKED, **rest):
    return {"method": "GET", "path": f"/v1/skills/{path}/resolve", "as": who, "headers": headers, **rest}


STEPS = [
    get("root-skill/1.0.0", status=200), get("leaf-one/1.0.0", status=200, headers={}), get("leaf-one/1.0.0", status=200, headers={"X-Request-ID": "not one"}),
    *(get(name + "/1.0.0", status=404) for name in ("sleeps", "not-granted", "on-ungranted", "on-sleeping", "on-missing", "on-nested", "on-unstored", "unstored", "absent-one")),
    get("leaf-one/1.0.1", status=404), get("abc/1.0.0", status=422), get("leaf-one/1.0", status=422), get("leaf-one/1.0.0", DEMO, status=404), get("leaf-one/1.0.0", "", status=401),
    get("leaf-one/1.0.0", "sre_" + "x" * 40, status=401),
    {"sql": "ALTER TABLE audit_events ADD CONSTRAINT parity_broken CHECK (false) NOT VALID"}, get("leaf-one/1.0.0", status=503, name="no audit, no answer"),
    {"sql": "ALTER TABLE audit_events DROP CONSTRAINT parity_broken"},
    {"sql": "ALTER TABLE skill_versions RENAME TO skill_versions_away"}, get("leaf-one/1.0.0", status=503, name="storage fails after the grant"),
    {"sql": "ALTER TABLE skill_versions_away RENAME TO skill_versions"},
    {"sql": "ALTER TABLE grants RENAME TO grants_away"}, get("leaf-one/1.0.0", status=503, name="storage fails before it"), {"sql": "ALTER TABLE grants_away RENAME TO grants"},
    {"sql": "UPDATE principals SET status = 'inactive' WHERE principal_id = 'incident-harness'"}, get("leaf-one/1.0.0", status=401, name="an inactive caller"),
]
