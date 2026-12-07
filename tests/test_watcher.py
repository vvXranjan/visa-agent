from visa_agent.rules_brain import watcher


def test_watcher_detects_changes(brain, tmp_path):
    pages = {}
    def fetch(url):
        if "evisa.gov.vn" in url:
            raise OSError("timed out")
        return pages.get(url, f"<html><script>x=1</script><p>Rules for {url}</p></html>")
    snap = tmp_path / "w.json"
    first = watcher.run(brain, fetch=fetch, path=snap)
    assert {r["status"] for r in first} == {"new", "error"}
    second = watcher.run(brain, fetch=fetch, path=snap)
    assert {r["status"] for r in second if r["status"] != "error"} == {"same"}

    url = "https://www.mea.gov.in/vffin.htm"
    pages[url] = "<p>Nepal: visa required now</p>"
    third = {r["url"]: r for r in watcher.run(brain, fetch=fetch, path=snap)}
    assert third[url]["status"] == "changed"
    assert "in-np@1" in third[url]["corridors"] and "in-bt@1" in third[url]["corridors"]


def test_markup_only_changes_ignored():
    a = watcher.page_text("<div class='a'><script>t=1</script>Fee is 90 EUR</div>")
    b = watcher.page_text("<section><script>t=2</script> Fee  is 90 EUR </section>")
    assert a == b == "Fee is 90 EUR"
