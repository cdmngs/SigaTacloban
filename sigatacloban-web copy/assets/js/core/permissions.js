export const roleLabels = Object.freeze({
  admin: "BFP Administrator",
  prevention: "Fire Prevention / Planning",
  operations: "Operations / Response",
  analyst: "Data Analyst",
});

export const rolePermissions = Object.freeze({
  admin: { routes: ["/dashboard", "/risk-map", "/weather", "/trends", "/what-if", "/ml-evaluation", "/incidents", "/coverage", "/alerts", "/reports", "/users"], capabilities: { dashboardMap: true, manageIncidents: true, importIncidents: true, generateReports: true, modelEvaluation: true, modelApprove: true, userManagement: true, runWhatIf: true, alertRules: true, stationPlanning: true } },
  prevention: { routes: ["/dashboard", "/risk-map", "/weather", "/trends", "/what-if", "/coverage", "/reports", "/alerts"], capabilities: { dashboardMap: true, manageIncidents: false, importIncidents: false, generateReports: true, modelEvaluation: false, modelApprove: false, userManagement: false, runWhatIf: true, alertRules: true, stationPlanning: true } },
  operations: { routes: ["/dashboard", "/risk-map", "/incidents", "/coverage", "/alerts"], capabilities: { dashboardMap: true, manageIncidents: true, importIncidents: true, generateReports: false, modelEvaluation: false, modelApprove: false, userManagement: false, runWhatIf: false, alertRules: false, stationPlanning: false } },
  analyst: { routes: ["/dashboard", "/risk-map", "/trends", "/weather", "/incidents", "/ml-evaluation", "/reports"], capabilities: { dashboardMap: true, manageIncidents: false, importIncidents: false, generateReports: true, modelEvaluation: true, modelApprove: false, userManagement: false, runWhatIf: false, alertRules: false, stationPlanning: false } },
});

export function canAccessRoute(role, path) {
  return Boolean(rolePermissions[role]?.routes.includes(path));
}

export function filterNavigationGroups(role, groups) {
  const routes = rolePermissions[role]?.routes || [];
  return groups
    .map((group) => ({
      ...group,
      links: group.links.filter(([, slug]) => routes.includes(`/${slug}`)),
    }))
    .filter((group) => group.links.length > 0);
}
