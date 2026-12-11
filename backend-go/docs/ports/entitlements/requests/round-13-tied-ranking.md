# Round 13 tied-ranking fixtures

Apply both fixtures to `backend-go/parity/corpus/entitlements/` on the captain integration branch. Round 12 [approved lexical order for ties inside one Firestore document](../../integration/answers/entitlements-same-document-ranking-ties.md). The existing corpus covers first-seen order across separate documents.

The inputs come from Round 10 `86d97bfbbd99c5d43514f67e66ce273cb5971fe8`. `then` is the local Python recorder output at Round 12 `1961f51dd5922cf59c8846f17ddfb2c3e11849f0`. `expect_go` changes only the six measured feature positions and preserves the Python read budgets of seven and five.

Copy the JSON blocks verbatim to their named paths, then add the two case IDs and SHA-256 digests to the manifest’s file-name order. Run `make parity-rerecord UNIT=entitlements`, `make parity UNIT=entitlements` and `make parity-selftest UNIT=entitlements` from `backend-go`.

Local Round 12 replay passed **32/32 (1.00)** with 1,023 comparisons, zero errors, zero unexplained differences and zero cost overruns. Comparator self-test detected 152/152 mutations and the token self-test detected 8/8. Reverse-order Python rerecord reproduced all 32 cases and the manifest before applying the Go expectations.

| Case ID | Manifest SHA-256 |
| --- | --- |
| `entitlements-llm-five-same-document-ties` | `7220a11480372b3c4f161122c3a415c585ee38f7ca55b8632fccbc7b0252d3d7` |
| `entitlements-llm-three-same-document-ties` | `6f4ac105d4dc7d767c6e7005dc50a25603409ff9e645e0bd9c7b63772bdfa2e4` |

## `entitlements-llm-five-same-document-ties.json`

```json
{
  "expect_go": {
    "body": {
      "period_days": 1,
      "summary": {
        "a": {
          "call_count": 1,
          "input_tokens": 1,
          "output_tokens": 2
        },
        "b": {
          "call_count": 1,
          "input_tokens": 1,
          "output_tokens": 2
        },
        "c": {
          "call_count": 1,
          "input_tokens": 1,
          "output_tokens": 2
        },
        "d": {
          "call_count": 1,
          "input_tokens": 1,
          "output_tokens": 2
        },
        "e": {
          "call_count": 1,
          "input_tokens": 1,
          "output_tokens": 2
        },
        "f": {
          "call_count": 1,
          "input_tokens": 1,
          "output_tokens": 2
        },
        "late_feature": {
          "call_count": 0,
          "input_tokens": 5,
          "output_tokens": 0
        }
      },
      "top_features": [
        {
          "call_count": 0,
          "feature": "late_feature",
          "input_tokens": 5,
          "output_tokens": 0,
          "total_tokens": 5
        },
        {
          "call_count": 1,
          "feature": "a",
          "input_tokens": 1,
          "output_tokens": 2,
          "total_tokens": 3
        },
        {
          "call_count": 1,
          "feature": "b",
          "input_tokens": 1,
          "output_tokens": 2,
          "total_tokens": 3
        },
        {
          "call_count": 1,
          "feature": "c",
          "input_tokens": 1,
          "output_tokens": 2,
          "total_tokens": 3
        },
        {
          "call_count": 1,
          "feature": "d",
          "input_tokens": 1,
          "output_tokens": 2,
          "total_tokens": 3
        }
      ]
    },
    "cost": {
      "firestore_deletes": 0,
      "firestore_reads": 7,
      "firestore_writes": 0,
      "llm_calls": {},
      "llm_prompt_bytes": 0
    },
    "effects": [],
    "firestore_after": {},
    "headers": {
      "content-type": "application/json"
    },
    "status": 200
  },
  "given": {
    "clock": "2026-01-15T03:00:00Z",
    "faults": [],
    "firestore": {
      "users/uid-test-entitlements": {
        "fields": {
          "time_zone": {
            "stringValue": "America/New_York"
          }
        }
      },
      "users/uid-test-entitlements/llm_usage/2026-01-13": {
        "fields": {
          "before_cutoff": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "input_tokens": {
                        "integerValue": "900"
                      }
                    }
                  }
                }
              }
            }
          }
        }
      },
      "users/uid-test-entitlements/llm_usage/2026-01-14": {
        "fields": {
          "a": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "call_count": {
                        "integerValue": "1"
                      },
                      "input_tokens": {
                        "integerValue": "1"
                      },
                      "output_tokens": {
                        "integerValue": "2"
                      }
                    }
                  }
                }
              }
            }
          },
          "b": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "call_count": {
                        "integerValue": "1"
                      },
                      "input_tokens": {
                        "integerValue": "1"
                      },
                      "output_tokens": {
                        "integerValue": "2"
                      }
                    }
                  }
                }
              }
            }
          },
          "c": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "call_count": {
                        "integerValue": "1"
                      },
                      "input_tokens": {
                        "integerValue": "1"
                      },
                      "output_tokens": {
                        "integerValue": "2"
                      }
                    }
                  }
                }
              }
            }
          },
          "d": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "call_count": {
                        "integerValue": "1"
                      },
                      "input_tokens": {
                        "integerValue": "1"
                      },
                      "output_tokens": {
                        "integerValue": "2"
                      }
                    }
                  }
                }
              }
            }
          },
          "e": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "call_count": {
                        "integerValue": "1"
                      },
                      "input_tokens": {
                        "integerValue": "1"
                      },
                      "output_tokens": {
                        "integerValue": "2"
                      }
                    }
                  }
                }
              }
            }
          },
          "f": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "call_count": {
                        "integerValue": "1"
                      },
                      "input_tokens": {
                        "integerValue": "1"
                      },
                      "output_tokens": {
                        "integerValue": "2"
                      }
                    }
                  }
                }
              }
            }
          }
        }
      },
      "users/uid-test-entitlements/llm_usage/z-not-a-date": {
        "fields": {
          "late_feature": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "input_tokens": {
                        "integerValue": "5"
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    },
    "id_seed": 7,
    "objects": {},
    "providers": [],
    "redis": {}
  },
  "id": "entitlements-llm-five-same-document-ties",
  "normalize": [],
  "python": {
    "commit": "fbbdf09155dea51e52ac776018e7496a9eac7e4d",
    "recorder": "port-goldens/1"
  },
  "rules": [
    "entitlements.llm-usage"
  ],
  "schema": "parity-case/v1",
  "then": {
    "body": {
      "period_days": 1,
      "summary": {
        "a": {
          "call_count": 1,
          "input_tokens": 1,
          "output_tokens": 2
        },
        "b": {
          "call_count": 1,
          "input_tokens": 1,
          "output_tokens": 2
        },
        "c": {
          "call_count": 1,
          "input_tokens": 1,
          "output_tokens": 2
        },
        "d": {
          "call_count": 1,
          "input_tokens": 1,
          "output_tokens": 2
        },
        "e": {
          "call_count": 1,
          "input_tokens": 1,
          "output_tokens": 2
        },
        "f": {
          "call_count": 1,
          "input_tokens": 1,
          "output_tokens": 2
        },
        "late_feature": {
          "call_count": 0,
          "input_tokens": 5,
          "output_tokens": 0
        }
      },
      "top_features": [
        {
          "call_count": 0,
          "feature": "late_feature",
          "input_tokens": 5,
          "output_tokens": 0,
          "total_tokens": 5
        },
        {
          "call_count": 1,
          "feature": "f",
          "input_tokens": 1,
          "output_tokens": 2,
          "total_tokens": 3
        },
        {
          "call_count": 1,
          "feature": "d",
          "input_tokens": 1,
          "output_tokens": 2,
          "total_tokens": 3
        },
        {
          "call_count": 1,
          "feature": "e",
          "input_tokens": 1,
          "output_tokens": 2,
          "total_tokens": 3
        },
        {
          "call_count": 1,
          "feature": "a",
          "input_tokens": 1,
          "output_tokens": 2,
          "total_tokens": 3
        }
      ]
    },
    "cost": {
      "firestore_deletes": 0,
      "firestore_reads": 7,
      "firestore_writes": 0,
      "llm_calls": {},
      "llm_prompt_bytes": 0
    },
    "effects": [],
    "firestore_after": {},
    "headers": {
      "content-type": "application/json"
    },
    "status": 200
  },
  "unit": "entitlements",
  "when": {
    "headers": [
      [
        "Authorization",
        "Bearer apitest-admin-key-0123456789abcdefuid-test-entitlements"
      ]
    ],
    "method": "GET",
    "path": "/v1/users/me/llm-usage",
    "query": [
      [
        "days",
        "1"
      ]
    ]
  }
}
```

## `entitlements-llm-three-same-document-ties.json`

```json
{
  "expect_go": {
    "body": [
      {
        "call_count": 0,
        "feature": "late_feature",
        "input_tokens": 5,
        "output_tokens": 0,
        "total_tokens": 5
      },
      {
        "call_count": 1,
        "feature": "a",
        "input_tokens": 1,
        "output_tokens": 2,
        "total_tokens": 3
      },
      {
        "call_count": 1,
        "feature": "b",
        "input_tokens": 1,
        "output_tokens": 2,
        "total_tokens": 3
      }
    ],
    "cost": {
      "firestore_deletes": 0,
      "firestore_reads": 5,
      "firestore_writes": 0,
      "llm_calls": {},
      "llm_prompt_bytes": 0
    },
    "effects": [],
    "firestore_after": {},
    "headers": {
      "content-type": "application/json"
    },
    "status": 200
  },
  "given": {
    "clock": "2026-01-15T03:00:00Z",
    "faults": [],
    "firestore": {
      "users/uid-test-entitlements": {
        "fields": {
          "time_zone": {
            "stringValue": "America/New_York"
          }
        }
      },
      "users/uid-test-entitlements/llm_usage/2026-01-13": {
        "fields": {
          "before_cutoff": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "input_tokens": {
                        "integerValue": "900"
                      }
                    }
                  }
                }
              }
            }
          }
        }
      },
      "users/uid-test-entitlements/llm_usage/2026-01-14": {
        "fields": {
          "a": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "call_count": {
                        "integerValue": "1"
                      },
                      "input_tokens": {
                        "integerValue": "1"
                      },
                      "output_tokens": {
                        "integerValue": "2"
                      }
                    }
                  }
                }
              }
            }
          },
          "b": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "call_count": {
                        "integerValue": "1"
                      },
                      "input_tokens": {
                        "integerValue": "1"
                      },
                      "output_tokens": {
                        "integerValue": "2"
                      }
                    }
                  }
                }
              }
            }
          },
          "c": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "call_count": {
                        "integerValue": "1"
                      },
                      "input_tokens": {
                        "integerValue": "1"
                      },
                      "output_tokens": {
                        "integerValue": "2"
                      }
                    }
                  }
                }
              }
            }
          },
          "d": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "call_count": {
                        "integerValue": "1"
                      },
                      "input_tokens": {
                        "integerValue": "1"
                      },
                      "output_tokens": {
                        "integerValue": "2"
                      }
                    }
                  }
                }
              }
            }
          },
          "e": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "call_count": {
                        "integerValue": "1"
                      },
                      "input_tokens": {
                        "integerValue": "1"
                      },
                      "output_tokens": {
                        "integerValue": "2"
                      }
                    }
                  }
                }
              }
            }
          },
          "f": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "call_count": {
                        "integerValue": "1"
                      },
                      "input_tokens": {
                        "integerValue": "1"
                      },
                      "output_tokens": {
                        "integerValue": "2"
                      }
                    }
                  }
                }
              }
            }
          }
        }
      },
      "users/uid-test-entitlements/llm_usage/z-not-a-date": {
        "fields": {
          "late_feature": {
            "mapValue": {
              "fields": {
                "model": {
                  "mapValue": {
                    "fields": {
                      "input_tokens": {
                        "integerValue": "5"
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    },
    "id_seed": 7,
    "objects": {},
    "providers": [],
    "redis": {}
  },
  "id": "entitlements-llm-three-same-document-ties",
  "normalize": [],
  "python": {
    "commit": "fbbdf09155dea51e52ac776018e7496a9eac7e4d",
    "recorder": "port-goldens/1"
  },
  "rules": [
    "entitlements.top-features"
  ],
  "schema": "parity-case/v1",
  "then": {
    "body": [
      {
        "call_count": 0,
        "feature": "late_feature",
        "input_tokens": 5,
        "output_tokens": 0,
        "total_tokens": 5
      },
      {
        "call_count": 1,
        "feature": "f",
        "input_tokens": 1,
        "output_tokens": 2,
        "total_tokens": 3
      },
      {
        "call_count": 1,
        "feature": "d",
        "input_tokens": 1,
        "output_tokens": 2,
        "total_tokens": 3
      }
    ],
    "cost": {
      "firestore_deletes": 0,
      "firestore_reads": 5,
      "firestore_writes": 0,
      "llm_calls": {},
      "llm_prompt_bytes": 0
    },
    "effects": [],
    "firestore_after": {},
    "headers": {
      "content-type": "application/json"
    },
    "status": 200
  },
  "unit": "entitlements",
  "when": {
    "headers": [
      [
        "Authorization",
        "Bearer apitest-admin-key-0123456789abcdefuid-test-entitlements"
      ]
    ],
    "method": "GET",
    "path": "/v1/users/me/llm-usage/top-features",
    "query": [
      [
        "days",
        "1"
      ]
    ]
  }
}
```
