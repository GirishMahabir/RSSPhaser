def test_admin_lists_users_and_workspaces(admin_client):
    assert admin_client.get("/admin/accounts/user/").status_code == 200
    assert admin_client.get("/admin/accounts/workspace/").status_code == 200


def test_workspace_add_page_is_not_available(admin_client):
    assert admin_client.get("/admin/accounts/workspace/add/").status_code == 403
