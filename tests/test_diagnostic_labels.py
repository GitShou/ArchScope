from archscope.diagnostic_labels import label_diagnostics


def test_diagnostic_labels_use_the_catalog_and_never_echo_messages():
    graph = {
        "diagnostics": [
            {"code": "UNSUPPORTED_RESOURCE_TYPE", "message": "private"},
            {"code": "NESTED_PARAMETER_MISSING"},
            {"code": "FUTURE_CODE", "message": "private"},
        ]
    }
    label_diagnostics(graph)
    known, nested, unknown = graph["diagnostics"]
    assert "一覧" in known["title"] and "private" not in known["title"]
    assert nested["title"]
    assert "title" not in unknown


def test_unresolved_secrets_count_occurrences_without_retaining_names(tmp_path):
    from archscope.analysis import analyze_project

    (tmp_path / "orders.yml").write_text("""Resources:
  ApiServer:
    Type: AWS::Lambda::Function
    Properties:
      Environment:
        Variables:
          A: '{{resolve:ssm:/absent-a}}'
          B: '{{resolve:ssm:/absent-b}}'
""")
    data = analyze_project(tmp_path, None)
    rows = [d for d in data["diagnostics"] if d["code"] == "CFN_DYNAMIC_UNRESOLVED"]
    assert len(rows) == 1 and rows[0]["count"] == 2
    assert "absent" not in str(rows)
