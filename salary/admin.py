from django.contrib import admin

from salary.models import Payslip, SalaryDetail


@admin.register(SalaryDetail)
class SalaryDetailAdmin(admin.ModelAdmin):
    list_display = ('staff', 'effective_from', 'gross_salary', 'pf_type', 'esi', 'updated_at')
    list_filter = ('pf_type', 'esi')
    list_select_related = ('staff',)
    search_fields = ('staff__full_name', 'staff__employee_id')


@admin.register(Payslip)
class PayslipAdmin(admin.ModelAdmin):
    list_display = ('staff', 'year', 'month', 'gross_salary', 'lop_days', 'net_pay', 'created_at')
    list_filter = ('year', 'month')
    list_select_related = ('staff',)
    search_fields = ('staff__full_name', 'staff__employee_id')
