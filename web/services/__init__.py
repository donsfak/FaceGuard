"""Règles métier de la plateforme, indépendantes de FastAPI : elles reçoivent des
données simples (noms, octets d'image) et lèvent ServiceError en cas de refus.
Les routeurs (web/routers/) ne font que traduire HTTP <-> services."""
