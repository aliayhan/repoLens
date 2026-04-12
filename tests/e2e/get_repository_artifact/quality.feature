Feature: Artifact content quality
  As a developer, I expect artifacts to be genuinely useful —
  capturing real domain knowledge, not just structurally valid JSON.

  Quality is measured by concept coverage: the fraction of expected domain
  terms that appear in the artifact title + summary (case-insensitive).
  Artifacts are located by type and best concept match — no hardcoded IDs —
  so these scenarios run against any build.

  Background:
    Given the paperless-ngx repository has been ingested

  Scenario Outline: Feature artifacts cover expected domain concepts
    When I find the best FEATURE artifact covering "<concepts>"
    Then the artifact text covers at least <min_pct>% of the concepts "<concepts>"
    And the artifact confidence is at least <min_confidence>

    Examples:
      | concepts                                       | min_pct | min_confidence |
      | search, auto-completion, index, query, tantivy | 60      | 80             |
      | email, import, attachment, account, rule       | 60      | 80             |
      | permission, user, access, role                 | 60      | 75             |
      | workflow, trigger, action, document            | 60      | 75             |

  Scenario Outline: Architecture artifacts describe structural components
    When I find the best ARCHITECTURE artifact covering "<concepts>"
    Then the artifact text covers at least <min_pct>% of the concepts "<concepts>"
    And the artifact has at least <min_links> evidence links

    Examples:
      | concepts                            | min_pct | min_links |
      | celery, task, queue, worker         | 50      | 1         |
      | consumer, document, consumption     | 50      | 1         |
      | api, endpoint, authentication       | 50      | 1         |
      | database, postgresql, mariadb        | 50      | 1         |

  Scenario Outline: Flow artifacts trace processing end-to-end
    When I find the best FLOW artifact covering "<concepts>"
    Then the artifact text covers at least <min_pct>% of the concepts "<concepts>"
    And the artifact confidence is at least <min_confidence>

    Examples:
      | concepts                           | min_pct | min_confidence |
      | document, consume, process         | 50      | 60             |
      | email, import, process, attachment | 50      | 60             |
      | workflow, trigger, action          | 50      | 60             |

  Scenario: Repo summary captures the project domain accurately
    When I fetch the REPO_SUMMARY artifact
    Then the artifact text covers at least 60% of the concepts "document, search, workflow, api"
    And the artifact has key terms
    And the artifact has tags
