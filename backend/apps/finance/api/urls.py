from django.urls import path

from . import views

urlpatterns = [
    path("accounts", views.AccountListCreateView.as_view(), name="finance-account-list"),
    path("accounts/<uuid:pk>", views.AccountDetailView.as_view(), name="finance-account-detail"),
    path("categories", views.CategoryListCreateView.as_view(), name="finance-category-list"),
    path(
        "categories/<uuid:pk>", views.CategoryDetailView.as_view(), name="finance-category-detail"
    ),
    path("category-rules", views.RuleListCreateView.as_view(), name="finance-rule-list"),
    path("category-rules/<uuid:pk>", views.RuleDetailView.as_view(), name="finance-rule-detail"),
    path("merchants", views.MerchantListView.as_view(), name="finance-merchant-list"),
    path("transactions", views.TransactionListCreateView.as_view(), name="finance-tx-list"),
    path("transactions/<uuid:pk>", views.TransactionDetailView.as_view(), name="finance-tx-detail"),
    path("imports", views.ImportListCreateView.as_view(), name="finance-import-list"),
    path("imports/<uuid:pk>", views.ImportDetailView.as_view(), name="finance-import-detail"),
    path("accounting-policy", views.PolicyView.as_view(), name="finance-policy"),
    path("budgets", views.BudgetListCreateView.as_view(), name="finance-budget-list"),
    path("budgets/status", views.BudgetStatusView.as_view(), name="finance-budget-status"),
    path("budgets/<uuid:pk>", views.BudgetDetailView.as_view(), name="finance-budget-detail"),
    path("reports/monthly", views.MonthlyReportView.as_view(), name="finance-report-monthly"),
]
