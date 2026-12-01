from fastapi import APIRouter
from app.domains.patients.api.router import router as patients_router
from app.domains.users.api.router import router as users_router
from app.domains.enterprises.api.router import router as enterprises_router
from app.domains.masters.api.router import router as masters_router
from app.domains.Headquarters.api.router import router as headquarters_router
from app.domains.contractstariffs.api.router import router as contractstariffs_router
from app.domains.samples.api.router import router as samples_router
from app.domains.testslabs.api.router import router as testslabs_router
from app.domains.studieslab.api.router import router as studieslab_router
from app.domains.orders.api.router import router as orders_router
from app.domains.analyzers.api.router import router as analyzers_router
from app.domains.interfaces.api.router import router as interfaces_router
from app.domains.locations.api.router import router as locations_router
from app.domains.cities.api.router import router as cities_router
from app.domains.laboratories.api.router import router as laboratories_router
from app.domains.reports.api.router import router as reports_router
from app.domains.reports.api.router_v2 import router as reports_v2_router
from app.domains.billing.api.router import router as billing_router
from app.domains.requests.api.router import router as requests_router
from app.integrations.InterfazDG.router import router as interfaz_dg_router, router_ft as interfaz_dg_ft_router
from app.domains.traces.api.router import router as traces_router
from app.domains.seroteca.api.router import router as seroteca_router
from app.domains.kpis.api.router import router as kpis_router
from app.domains.annexes.api.router import router as annexes_router
from app.domains.remissions.api.router import router as remissions_router, ext_lab_router
from app.domains.compound_templates.api.router import router as compound_templates_router
from app.domains.app_results_page.api.router import router as app_results_page_router
from app.domains.worksheets.api.router import router as worksheets_router
from app.domains.medics.api.router import router as medics_router
from app.domains.alarms.api.router import router as alarms_router
from app.domains.documents.api.router import router as documents_router, order_router as order_documents_router

api_router = APIRouter()

api_router.include_router(patients_router, prefix="/patients", tags=["Patients"])
api_router.include_router(users_router, prefix="/users", tags=["Users"])
api_router.include_router(enterprises_router, prefix="/enterprises", tags=["Enterprises"])
api_router.include_router(masters_router, prefix="/masters", tags=["Masters"])
api_router.include_router(headquarters_router, prefix="/headquarters", tags=["Headquarters"])
api_router.include_router(contractstariffs_router, prefix="/contracts-tariffs", tags=["Contracts & Tariffs"])
api_router.include_router(samples_router, prefix="/samples", tags=["Samples"])
api_router.include_router(testslabs_router, prefix="/tests-lab", tags=["Tests Lab"])
api_router.include_router(studieslab_router, prefix="/studies-lab", tags=["Studies Lab"])
api_router.include_router(orders_router, prefix="/orders", tags=["Orders"])
api_router.include_router(analyzers_router, prefix="/analyzers", tags=["Analyzers"])
api_router.include_router(interfaces_router, prefix="/interfaces", tags=["Interfaces"])
api_router.include_router(locations_router, prefix="/locations", tags=["Locations"])
api_router.include_router(cities_router, prefix="/cities", tags=["Cities"])
api_router.include_router(laboratories_router, prefix="/laboratories", tags=["Laboratories"])
api_router.include_router(reports_router, prefix="/reports", tags=["Reports"])
api_router.include_router(reports_v2_router, prefix="/v2/reports", tags=["Reports v2"])
api_router.include_router(billing_router, prefix="/billing", tags=["Billing"])
api_router.include_router(requests_router, prefix="/inbound-orders", tags=["Inbound Orders"])
api_router.include_router(interfaz_dg_router, prefix="/Dinamica/Laboratorio", tags=["InterfazDG"])
api_router.include_router(interfaz_dg_ft_router, prefix="/DinamicaFT/Laboratorio", tags=["InterfazDG FT"])
api_router.include_router(traces_router, prefix="/traces", tags=["Traces"])
api_router.include_router(seroteca_router)
api_router.include_router(kpis_router, prefix="/kpis", tags=["KPIs"])
api_router.include_router(annexes_router, prefix="/annexes", tags=["Annexed Results"])
api_router.include_router(remissions_router, prefix="/remissions", tags=["Remissions"])
api_router.include_router(ext_lab_router, prefix="/external-laboratories", tags=["External Laboratories"])
api_router.include_router(compound_templates_router, prefix="/compound-templates", tags=["Compound Templates"])
api_router.include_router(app_results_page_router)
api_router.include_router(worksheets_router, prefix="/worksheets", tags=["Work Sheets"])
api_router.include_router(medics_router, prefix="/medics", tags=["Medics"])
api_router.include_router(alarms_router, prefix="/alarms", tags=["Alarms"])
api_router.include_router(documents_router, prefix="/documents", tags=["Documents"])
api_router.include_router(order_documents_router, prefix="/order-documents", tags=["Order Documents"])
