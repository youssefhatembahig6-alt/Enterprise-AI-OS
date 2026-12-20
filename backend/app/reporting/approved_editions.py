"""Reviewed NileTech document editions for the dashboard extractors.

Keys are hashes of the canonical text. No document contents or business values are
bundled. A matching filename alone never activates an aggregate. Updated editions
must be reviewed for schema and provenance before their digest is registered.
"""

EDITIONS: dict[str, tuple[str, str]] = {
    "83b7668ddce5b1d1e3ca02e4b3269c26f522509cb1405ea33840e9ecc0637ef0": (
        "executive-management",
        "priorities",
    ),
    "67aeeb0c3fe77449dba7b332a5003d499cf2f929e026f0777d988ced83638ba6": (
        "executive-management",
        "decision",
    ),
    "fca4415ae2505e336acc11322577f4792f6711a522fe1587f73f81a7637e6804": (
        "hr",
        "attendance-2026-h1",
    ),
    "7225e17b2e13054291b68b2f0aa8d129d69984d9d0b555e68c811fbe7ae59999": (
        "hr",
        "leave-customer-support",
    ),
    "3e9ec89acdfc497c501f460c9b792d52cee16c8bdd53ea6107757cfc64295ae0": ("hr", "leave-engineering"),
    "cd905d5e5b1845a2a55ce6da465f3910eb15f15eeee2a3d92495c754ba5ea342": (
        "hr",
        "leave-executive-management",
    ),
    "834dc9064f97354826d109174c84654236648b4b21af1c7882147ee24d317678": ("hr", "leave-finance"),
    "f66082efe695c5f3b1867c34a4b56bbf5cae78fde96add0fb102d4560b668418": ("hr", "leave-hr"),
    "0f369e364060581162cc878c09a4df0855401ddb9f97fab32acf8a6013534c07": ("hr", "leave-legal"),
    "848dfbc9f361ca8076182c251e64abbb617c87d7efad81e29483b9be925e22f7": ("hr", "leave-operations"),
    "128a9d6ff554d9d83d0e3c7aa654638a3fd58b2c7ff94db59f7a49ef009ecd37": ("hr", "leave-sales"),
    "3f6399dcb43bfb9557964c65021cd606a9bd8165a394fef87b9e9593d983b639": (
        "operations",
        "office-alx",
    ),
    "071469bb5f54615699ebff3d7a2734ef9861da7f2191a9ea7230727153c3f1da": (
        "operations",
        "office-cai",
    ),
    "c655dcc199fe007bfbbeb4dc97385a572bab1d16401e12e03d1cadae133a4b4b": (
        "operations",
        "office-dxb",
    ),
    "e321504e1d89158c93ffe868a668ae416b962523b29c5640dd4c50a392eb985c": (
        "hr",
        "staffing-customer-support",
    ),
    "00e43c44e53094cdfdb026dc8e8e319979b3c34546cc682e84cc0b9219c2c283": (
        "hr",
        "staffing-engineering",
    ),
    "eaeb59b8f825c63596d57ca4ceea55d72b47a077d70dea71badbe10d73d213ae": (
        "hr",
        "staffing-executive-management",
    ),
    "25d30338ba51aec6ba2cfc834f774fb47ef9f412333396ad3080f76b5c8ef2c6": ("hr", "staffing-finance"),
    "ca0de56e8a290d5c2f24691ff6887c7f405f429fddc39787cb3698b4c2eeb89d": ("hr", "staffing-hr"),
    "499aa715e2d7742345bc670ee48c806d6b30c821cb97c3e791c802327c677ebc": ("hr", "staffing-legal"),
    "a34c62a3221254504dbffcd381c3519ed77d0b0e89c8774dbe4ed1cbaba7b5c8": (
        "hr",
        "staffing-operations",
    ),
    "7ae80aaf5d3100ef10a57e91bb0c53ee350143e78bd383fb99a1e721c04f89a6": ("hr", "staffing-sales"),
    "2b5586419d77be46a5a6953ec0c72019e2b3fa2b56b891a3fbc053016a8148ce": (
        "sales",
        "targets-2024-q3",
    ),
    "094b8b291c9dfccd09972eb3112015180643881584c576a8dc72f466d43cab55": (
        "sales",
        "targets-2024-q4",
    ),
    "2e2128ffa3fe93060f2e13f180adbd505957f1527fd19eb6eae11d98e71960ef": (
        "sales",
        "targets-2025-q1",
    ),
    "117c85a0f01b746ff4b51be1a5466aed51af24c244213c47cd15f5e6c7fac4d0": (
        "sales",
        "targets-2025-q2",
    ),
    "cb20b7b510409d33e14b5e46731399d5367132aaae33b3195dbe23a0a510fdf8": (
        "sales",
        "targets-2025-q3",
    ),
    "9ab0ca6c47923acdf2ac8fc427f3b4303bc41ceac78e9e428145ff371bbb212e": (
        "sales",
        "targets-2025-q4",
    ),
    "b7e8eac9eb2bb4cef329de39493b78676bece302a950dd5bfaa3c171cf0dbd6a": (
        "sales",
        "targets-2026-q1",
    ),
    "cd9a254799007c5c1c624786ad23225120d35a1ced6b4f24a8bf00fc317cd042": (
        "sales",
        "targets-2026-q2",
    ),
}
