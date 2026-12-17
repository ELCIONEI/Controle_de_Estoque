// ============================================================================
// Markt-Plus — Upgrade Script v1.4 -> v1.5 (100% Aditivo / Zero Breaking Changes)
// ONTOLOGY_VERSION: v1.5
//
// Tabela Aditiva:
//   - Nos adicionados: 3 (:DependenteS, :DependenteAtivO, :DependenteRemovidO)
//   - Relacionamentos adicionados: 5 (TEM_DEPENDENTES, HAS_DEPENDENTE_ATIVO_STATE,
//     HAS_DEPENDENTE_REMOVIDO_STATE, IS_DEPENDENTE_ATIVO, IS_DEPENDENTE_REMOVIDO)
//   - Elementos existentes alterados: 0
//   - Propriedades tornadas obrigatorias em dados existentes: 0
// ============================================================================

// Passo 1: Evoluir GRAPH TYPE de forma aditiva (Cypher 25)
CYPHER 25
ALTER CURRENT GRAPH TYPE ADD {
    (deps:DependenteS => { Name :: STRING NOT NULL }) REQUIRE (deps.Name) IS KEY,
    (depa:DependenteAtivO => { Status :: STRING NOT NULL }) REQUIRE (depa.Status) IS KEY,
    (depr:DependenteRemovidO => { Status :: STRING NOT NULL }) REQUIRE (depr.Status) IS KEY,
    (:Empresa)-[:TEM_DEPENDENTES => {}]->(:DependenteS),
    (:DependenteS)-[:HAS_DEPENDENTE_ATIVO_STATE => {}]->(:DependenteAtivO),
    (:DependenteS)-[:HAS_DEPENDENTE_REMOVIDO_STATE => {}]->(:DependenteRemovidO),
    (:DependenteAtivO)-[:IS_DEPENDENTE_ATIVO => {Desde :: ZONED DATETIME NOT NULL}]->(:Dependente),
    (:DependenteRemovidO)-[:IS_DEPENDENTE_REMOVIDO => {DataHora :: ZONED DATETIME NOT NULL}]->(:Dependente)
};

// Passo 2: Criar arvore de colecoes de estado para Dependentes (idempotente)
MATCH (e:Empresa)
WITH head(collect(e)) AS emp
MERGE (deps:DependenteS {Name: 'DependenteS'})
MERGE (depa:DependenteAtivO {Status: 'Ativo'})
MERGE (depr:DependenteRemovidO {Status: 'Removido'})
MERGE (emp)-[:TEM_DEPENDENTES]->(deps)
MERGE (deps)-[:HAS_DEPENDENTE_ATIVO_STATE]->(depa)
MERGE (deps)-[:HAS_DEPENDENTE_REMOVIDO_STATE]->(depr);

// Passo 3: Backfill de todos os (:Dependente) existentes sem estado para (:DependenteAtivO)
MATCH (depa:DependenteAtivO {Status: 'Ativo'})
MATCH (d:Dependente)
WHERE NOT EXISTS { (d)<-[:IS_DEPENDENTE_ATIVO|IS_DEPENDENTE_REMOVIDO]-() }
CREATE (depa)-[:IS_DEPENDENTE_ATIVO {Desde: datetime()}]->(d);

// Passo 4: Query de verificacao (deve retornar sem_estado = 0 e duplicados = 0)
MATCH (d:Dependente)
OPTIONAL MATCH (st)-[r:IS_DEPENDENTE_ATIVO|IS_DEPENDENTE_REMOVIDO]->(d)
WITH d, count(r) AS qtd_estados
RETURN count(d) AS total_dependentes,
       count(CASE WHEN qtd_estados = 0 THEN 1 END) AS sem_estado,
       count(CASE WHEN qtd_estados > 1 THEN 1 END) AS estados_duplicados;
