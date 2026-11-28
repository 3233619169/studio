import * as React from "react"

/**
 * /admin 路由壳：管理台是低频入口，重图表/表格库（recharts、d3、@tanstack/react-table）
 * 不该进主入口包。懒加载声明放在 admin 模块内，router.tsx 只引用本组件，
 * 既保住分包，也不给路由表新增「文件内定义组件」的 react-refresh 告警。
 */
const AdminDashboard = React.lazy(() =>
  import("./AdminDashboard").then((module) => ({ default: module.AdminDashboard })),
)

export function AdminRoute() {
  return (
    <React.Suspense
      fallback={
        <div className="text-ui-label text-muted-foreground p-8" role="status">
          正在载入管理台…
        </div>
      }
    >
      <AdminDashboard />
    </React.Suspense>
  )
}
