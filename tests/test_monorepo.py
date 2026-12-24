"""Next.js app roots and method bindings, using synthetic, in-memory source only."""

from collections import defaultdict
from pathlib import PurePosixPath

from archscope import application, client_analysis, server_analysis
from archscope.app_inventory import Inventory


def assemble(**repositories):
    units = []
    for repo, files in repositories.items():
        inventory = Inventory(repo)
        for file, source in files.items():
            inventory.capture(PurePosixPath(file), file, source)
        units.append(inventory.finish([]))
    graph = {
        "nodes": {},
        "edges": [],
        "metadata": {"repositories": []},
        "diagnostics": [],
        "_applications": units,
    }
    application.assemble(graph, {}, defaultdict(set))
    return graph


def scoped(prefix, files):
    return {prefix + file: source for file, source in files.items()}


WEB = {
    "package.json": '{"dependencies":{"next":"*"}}',
    "app/(home)/users/[id]/page.tsx": """import {Screen} from '@/modules/users/page';
export default Screen;""",
    "modules/users/page.tsx": """export function Screen(){fetch('/api/users/5');return <div/>}""",
    "app/api/users/[id]/route.ts": """export {GET} from "@/modules/users/route";
export const POST = wrap({handler: async () => 'ok'});""",
    "modules/users/route.ts": """import {Pool} from 'pg';const db=new Pool();
export function GET(){ db.query('SELECT 1') }""",
}


def test_nested_next_and_standalone_use_the_same_routes_and_module_aliases():
    for prefix in ("", "apps/web/", "custom/dashboard/"):
        files = scoped(prefix, WEB)
        if prefix:
            files["modules/users/page.tsx"] = "export function Screen(){return null}"
        client = client_analysis.analyze(files)
        assert [p["label"] for p in client["pages"]] == ["/users/[id]"]
        call = next(c for c in client["calls"] if c["steps"][0]["kind"] == "page")
        assert call["file"] == prefix + "modules/users/page.tsx"
        server = server_analysis.analyze(files)
        routes = {r["method"]: r for r in server["routes"]}
        assert set(routes) == {"GET", "POST"}
        assert {r["path"] for r in routes.values()} == {"/api/users/[id]"}
        assert routes["GET"]["steps"][0]["file"] == prefix + "modules/users/route.ts"
        assert routes["GET"]["steps"][-1]["operation"] == "SELECT"
        assert routes["POST"]["steps"][0]["reason"]
        graph = assemble(web=files)
        assert "Express" not in graph["application"]["technologies"]
        assert "Next.js" in graph["application"]["technologies"]
        flows = graph["application"]["flows"]
        assert len(flows) == 2
        get = next(f for f in flows if f["method"] == "GET")
        assert [s["kind"] for s in get["steps"] if s["kind"] in ("page", "route", "database")] == [
            "page",
            "route",
            "database",
        ]


def test_same_relative_path_is_scoped_to_each_application_and_openapi_definition():
    files = {}
    for app in ("blue", "green"):
        files.update(
            scoped(
                f"apps/{app}/",
                {
                    "src/app/page.tsx": "export default function Page(){fetch('/api/orders')}",
                    "src/app/api/orders/route.ts": "export const GET=async ()=>'ok'",
                    "openapi.yaml": "openapi: 3.0.0\npaths:\n  /api/orders:\n    get: {}\n",
                },
            )
        )
    graph = assemble(mono=files)
    flows = graph["application"]["flows"]
    assert len(flows) == 2
    assert (
        len({n["logical_id"] for n in graph["nodes"].values() if n["type"] == "CI::Code::Page"})
        == 2
    )
    for flow in flows:
        assert flow["status"] == "matched"
        assert {s["kind"] for s in flow["steps"]} >= {"page", "route", "spec"}
        assert len({s["file"].split("/")[1] for s in flow["steps"]}) == 1


def test_different_app_or_repository_is_never_a_relative_next_destination():
    front = {"apps/one/app/page.tsx": "export default function Page(){fetch('/api/orders')}"}
    back = {"apps/two/app/api/orders/route.ts": "export async function GET(){}"}
    for graph in (assemble(mono={**front, **back}), assemble(one=front, two=back)):
        flows = graph["application"]["flows"]
        assert len(flows) == 2
        page = next(f for f in flows if f["steps"][0]["kind"] == "page")
        assert page["status"] == "unmatched"
        assert not any(e["kind"] == "APP_REQUEST" for e in graph["edges"])


def test_no_route_from_helpers_types_private_segments_or_comments():
    files = {
        "apps/a/app/_private/route.ts": "export const POST=()=>{}",
        "apps/a/modules/route.ts": "export function PUT(){}",
        "apps/a/modules/page.tsx": "export default function View(){}",
        "apps/a/app/api/route.ts": "export type {POST} from './types'; // export const GET=()=>{}",
        "apps/a/app/api/x/route.ts": "export { type GET } from './types';",
        "apps/a/app/api/z/route.ts": "function GET(){}; export const dynamic='force-dynamic';",
        "apps/a/app/api/y/route.ts": "export const GET='not a handler';",
        "apps/a/app/(group)/status/route.ts": "export { handle as GET } from './missing';",
    }
    assert not client_analysis.analyze(files)["pages"]
    (route,) = server_analysis.analyze(files)["routes"]
    assert (route["method"], route["path"]) == ("GET", "/status")
    assert route["steps"][0]["reason"]


def test_root_directory_shadows_src_only_in_its_own_package():
    files = {
        "apps/web/app/page.tsx": "export default function Page(){fetch('/api/orders')}",
        "apps/web/src/app/api/orders/route.ts": "export function GET(){}",
        "apps/web/pages/home.tsx": "export default function Home(){}",
        "apps/web/src/pages/stale.tsx": "export default function Stale(){}",
        "apps/other/src/app/api/orders/route.ts": "export function GET(){}",
    }
    assert {p["label"] for p in client_analysis.analyze(files)["pages"]} == {"/", "/home"}
    (route,) = server_analysis.analyze(files)["routes"]
    assert route["app_root"] == "apps/other"
    assert not any(e["kind"] == "APP_REQUEST" for e in assemble(mono=files)["edges"])


def test_server_fetch_keeps_its_route_as_origin_and_aliases_do_not_escape():
    files = {
        "apps/web/app/api/route.ts": "export function GET(){fetch('/api/next')}",
        "apps/web/app/api/next/route.ts": "export function GET(){}",
        "apps/web/app/page.tsx": "import {View} from '@/components'; export default View;",
        "components.tsx": "export function View(){fetch('/outside')}",
    }
    client = client_analysis.analyze(files)
    assert [p["label"] for p in client["pages"]] == ["/"]
    calls = {r["path"]: r["steps"][0] for r in client["calls"]}
    assert calls["/api/next"]["kind"] == "route"
    assert calls["/outside"]["kind"] != "page"
    data = assemble(mono=files)["application"]
    flow = next(f for f in data["flows"] if f["path"] == "/api/next")
    assert [s["label"] for s in flow["steps"] if s["kind"] == "route"] == [
        "GET /api",
        "GET /api/next",
    ]
