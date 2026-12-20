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
    "7258923d3bc64a1d741782984fbe068abc6ea955a557dc6afad4ffc21f91c406": (
        "customer-support",
        "support-emea",
    ),
    "5736099cd3bc8d43fc34de09c4542c66b8cfc1b9c1691bf5ec639a06d9bd5a6c": (
        "customer-support",
        "support-europe",
    ),
    "b92df5d6b71bbb1a1bc134660f097d659261018d8d1587a4502e32a31c4cda9b": (
        "customer-support",
        "support-gulf",
    ),
    "ec3a9d60c03be46385459be39848199959eb0a1c049d91c41226eff152485d57": (
        "customer-support",
        "support-north-africa",
    ),
    "23bf00849e825a10924edff3998ec15d0032050233e55c27d43936dd00e09b4e": (
        "engineering",
        "incident-1014",
    ),
    "46e25c81a1c7f12e7f8de3991b7e426ceddccb44bb2feb12acef56cff81dcc8f": (
        "engineering",
        "line-analytics-workspace",
    ),
    "3b5a6b5c91774ceb12426bcafd93291a15b85c59b91bd18641bfa29c9c28a507": (
        "engineering",
        "line-document-intelligence-suite",
    ),
    "2a9364ad4a23bbec6c20b0031975b74bb6e3fffb1da1a384355a9bbe29db27b4": (
        "engineering",
        "line-implementation-services",
    ),
    "9de32cf63253e3fa9522e18fd6eb5025375da84e356db217cb1e9509f9a31f6c": (
        "engineering",
        "line-integration-gateway",
    ),
    "35d850e17648fd3ffb836dd350a4c4fed5f6fc555c41e6d5c90ce37084002d36": (
        "engineering",
        "line-managed-support-retainer",
    ),
    "e78e4892bbfc4c5318d454b92b70f64dcfb02ece1f6b483aba7df6509532a1d8": (
        "engineering",
        "line-workflow-automation-platform",
    ),
    "0032c4c1e865ec021491d7593be9ab95b964c51aa053cc32e89a2e0e6c6463fd": (
        "legal",
        "contract-0032c4c1e865",
    ),
    "050f97167ee822396e6236cc95173812011a5b50edd3dc40fbcb39cde478b4ea": (
        "legal",
        "contract-050f97167ee8",
    ),
    "08640e72eb0916c145835e9c3c005fed61ff6fce6090bcd12996fc5ea9553daf": (
        "legal",
        "contract-08640e72eb09",
    ),
    "0fa089791d7881ecb4a202635988cb1e8600370fd92f97250ec0aa29e8b4f300": (
        "legal",
        "contract-0fa089791d78",
    ),
    "10c785745f232591ba0410bb1899a47b5a949c56eb589e1ee5bdec088ce923c8": (
        "legal",
        "contract-10c785745f23",
    ),
    "1a5a44e88aa1df2a996398472732e416de1f7540b6678f88a85ac6cc4959ce25": (
        "legal",
        "contract-1a5a44e88aa1",
    ),
    "1c61853f32e6207ad1e34d04387ddb327159e29b7e8ded6c754411c73706b96a": (
        "legal",
        "contract-1c61853f32e6",
    ),
    "1c8aabcafef8e784dca468da6b187a937c6e30707e3cb0ea146ebf907a7c9b09": (
        "legal",
        "contract-1c8aabcafef8",
    ),
    "27b2807eec455bc7f98ff5df2fed0abd9d83ae23b366446ad492d14c1e33ab2b": (
        "legal",
        "contract-27b2807eec45",
    ),
    "2d5101e363f19276f4dfa2a73dba85d465488f2993ca56be2edfbf9eccc42825": (
        "legal",
        "contract-2d5101e363f1",
    ),
    "2e3ddc99d493b95efcc47432decabec39c648302518bbe277a95682ff2513c5c": (
        "legal",
        "contract-2e3ddc99d493",
    ),
    "32551ff6b7610df81c67384f3ba44be800128098947983a2fc40fe89abeeaebc": (
        "legal",
        "contract-32551ff6b761",
    ),
    "3319c4918273daacfda5a76faf9aba3fd696ea68b70b81646e4782d88788365f": (
        "legal",
        "contract-3319c4918273",
    ),
    "3663605670c98b67d6b539a2135c5f557545a773ff3bf49cad948cf29b65ecf9": (
        "legal",
        "contract-3663605670c9",
    ),
    "39a530e445deac528cbebf2d359a45b8fd6172630a1b6a92f624fe695c882b99": (
        "legal",
        "contract-39a530e445de",
    ),
    "3d5695584d674297af9c9c8ad3ae29be4622f32b094d8929f424690d1a0f8a69": (
        "legal",
        "contract-3d5695584d67",
    ),
    "4a6d15d5d50750332d3fdf6e679260fb7b327794f998a9c290b8a8ac49c0563a": (
        "legal",
        "contract-4a6d15d5d507",
    ),
    "4f3de4061081ea7360cea8d39075cdc8f853e0d6b4f212efec34794ffed2e295": (
        "legal",
        "contract-4f3de4061081",
    ),
    "52e87f4b7b486441bdc903edff9f8ede31ed7b7ad4ce1691a025f2afeea2c827": (
        "legal",
        "contract-52e87f4b7b48",
    ),
    "538c517969b00c8697260e8b3c5ee6f2839b3e3f4bef3e7a0274d59e9c386746": (
        "legal",
        "contract-538c517969b0",
    ),
    "5c28c88ea3b6769a6c409c07aa559d82e0b51d2d2b2807fa8f191912881c0363": (
        "legal",
        "contract-5c28c88ea3b6",
    ),
    "5e91a5861caef54a6ccf5f05b150a28a11585b08b7aff4d599dec1d0e1b45520": (
        "legal",
        "contract-5e91a5861cae",
    ),
    "693eb51b2c40082e59538d4cb303dcb2d81932748940238488edf37b92d535d6": (
        "legal",
        "contract-693eb51b2c40",
    ),
    "6953fbe6fbc736f6836a626c463d4404fb34b3368115f7d4c4d31ecff45bbfe8": (
        "legal",
        "contract-6953fbe6fbc7",
    ),
    "6d0a28a121f006246010ae011332248ba7f5af0e493dca35371f51f5f879f147": (
        "legal",
        "contract-6d0a28a121f0",
    ),
    "7e36ed971fe4736c397edbb297cf8789cf69447540d48fd0364ced6a5956e605": (
        "legal",
        "contract-7e36ed971fe4",
    ),
    "81034f969ab8e462c93c25586ae0615282a01587e4c4530d1e525f24f62649af": (
        "legal",
        "contract-81034f969ab8",
    ),
    "81ddff4526e09f00e861b7994a0dbbae1b84d9737bc742f4e72a7ac7c8f800fa": (
        "legal",
        "contract-81ddff4526e0",
    ),
    "86f2f8bd49f7d95ca933ecddf3f552777f2c7b2ec624bfed3637460f9c8c53ef": (
        "legal",
        "contract-86f2f8bd49f7",
    ),
    "8774be1dc191af578e6131de8ff1f1e0e46d267a2361b51d5e2b0fa7fe4c90de": (
        "legal",
        "contract-8774be1dc191",
    ),
    "93cfac16c27778b4a302ec15070f10ac0a7e1da267502a1f892a7cb5d503ce10": (
        "legal",
        "contract-93cfac16c277",
    ),
    "94a655a2f7dd6dd8ec60e255829e3a5067e210b43988a0a807aa514ad6aceae2": (
        "legal",
        "contract-94a655a2f7dd",
    ),
    "a11b05714358b80bafea2200019c251054e6bca4d0a747a0663b406fc07d8502": (
        "legal",
        "contract-a11b05714358",
    ),
    "a46c298e068e290805efbba19b2747e38b6abf2d804293e4a75bb5509838dedd": (
        "legal",
        "contract-a46c298e068e",
    ),
    "a9e34ce548cc92c0a38d8e47c941bdbd585e0263dbf078dc05a0eca042e4647f": (
        "legal",
        "contract-a9e34ce548cc",
    ),
    "afeaafa8051b74d61f82a8898a2a63b7821287d68e7f88538d63a838b1e0700e": (
        "legal",
        "contract-afeaafa8051b",
    ),
    "b054e8ef24343095eaa57e58f7d500e77309c1b126f4b52f74b78dea3e63b6e9": (
        "legal",
        "contract-b054e8ef2434",
    ),
    "b10ab796ed8922d6455078c5ec1a0eb8fe2e6a037de10522063a1755c765dbb2": (
        "legal",
        "contract-b10ab796ed89",
    ),
    "b36ad7e418c928fce10fd9ead44842412a02b920a90ff62d833eba749f53da14": (
        "legal",
        "contract-b36ad7e418c9",
    ),
    "b4d8826d9a64b67b5c317bc1b1cde98f3c9f7cef2708cd1934e6257ac7e3f80a": (
        "legal",
        "contract-b4d8826d9a64",
    ),
    "b52622b3f7efd1841c0684be004249458283bb772edff6748cca0d48f9ae64f3": (
        "legal",
        "contract-b52622b3f7ef",
    ),
    "b5a2a65d5ab4da8c7a2d8cfc4048d9cd6ca84cc5b9e13a17407a5ec61380e4cd": (
        "legal",
        "contract-b5a2a65d5ab4",
    ),
    "b60d9b22c93115e6e0772da7a60428f93fb8c5ee90581384d20f3e37cd4fc586": (
        "legal",
        "contract-b60d9b22c931",
    ),
    "b76fd67ad3189f6d139130273277a2d0841c82bc8c8a6f089dc25330f6e79802": (
        "legal",
        "contract-b76fd67ad318",
    ),
    "b88c53fab4426b9d24cdce2575f3a9bf83a6e540c75379dd9f50d7683734fa1c": (
        "legal",
        "contract-b88c53fab442",
    ),
    "bc23b3dfecb9e422866260102afeaadeb2aedc7ff121d444f5d2149a2b0f2044": (
        "legal",
        "contract-bc23b3dfecb9",
    ),
    "c1cbd73e13f29fc45951bd8a483623d6c4fc330795fd7190816495c02b13861c": (
        "legal",
        "contract-c1cbd73e13f2",
    ),
    "c31110e486fa9cd16fbc9d00dbca56203147691162cc035212cf1313c4992cc7": (
        "legal",
        "contract-c31110e486fa",
    ),
    "c3864dd6c007b5c5bc088bfa59b62e8486f4e2d829133a8d5ca62cf93f2ebdff": (
        "legal",
        "contract-c3864dd6c007",
    ),
    "c6c2dad929bdd833c49f86ce15024f5d98a9a97035519796ef552e8985d7ed05": (
        "legal",
        "contract-c6c2dad929bd",
    ),
    "ca2895950cba644bd0fa534e66e21097a4251bb8f0d9dda740457de13dfef7be": (
        "legal",
        "contract-ca2895950cba",
    ),
    "ce934c9242493b8450ca252f87b44a2d199b6057635b0072fd863eb2b706c098": (
        "legal",
        "contract-ce934c924249",
    ),
    "d1fff80cfee257cf72e5e4cc4e4816bf40f8c47dfce4427a445301d79fd67d7c": (
        "legal",
        "contract-d1fff80cfee2",
    ),
    "dcfa2175042f9f48af0650f73aa8ef8ef347473e83d06ed6cf7b498e0b9a6351": (
        "legal",
        "contract-dcfa2175042f",
    ),
    "e429161870673d5a575a97d06605c3f4ca049bb807a8f3c4bd0a337b4b40b7a9": (
        "legal",
        "contract-e42916187067",
    ),
    "f04f4793dd4c7eccc550291c3fef2ac09fc7fdef1ae11d17f933eb0252170d73": (
        "legal",
        "contract-f04f4793dd4c",
    ),
    "f78e6b650152f26bfefba2b62b3cca269b38d70f3f0f678f005924209b2fc351": (
        "legal",
        "contract-f78e6b650152",
    ),
    "f83be6eefea79fac62cdb7a9a179c595b55ee461895d663c557a3300b6e16e82": (
        "legal",
        "contract-f83be6eefea7",
    ),
    "f9ae2503e51b6aef012bf1a095d25827c904388fa064336fc6b52b301bd5500e": (
        "legal",
        "contract-f9ae2503e51b",
    ),
    "fe6d9d6c202599419261d292d6a8dcc1a066726171e2d58d2cc4aab9b087fc53": (
        "legal",
        "contract-fe6d9d6c2025",
    ),
}
