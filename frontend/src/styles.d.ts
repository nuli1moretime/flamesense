// 文件职责：声明前端样式导入的 TypeScript 类型约定。
// main.tsx 只通过副作用加载 CSS，不从样式文件读取值。
// esbuild 负责查找实际文件并打包，路径拼写错误仍会在构建时报告。
declare module "*.css" {}
