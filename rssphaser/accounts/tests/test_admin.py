def test_admin_lists_users_and_workspaces(admin_client):
    assert admin_client.get("/admin/accounts/user/").status_code == 200
    assert admin_client.get("/admin/accounts/workspace/").status_code == 200
