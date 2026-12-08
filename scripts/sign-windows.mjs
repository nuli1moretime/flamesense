// 文件职责：发布时按证书指纹调用 Windows SDK 签名工具。没有证书时保持未签名状态。
// 私钥留在 Windows 证书存储中，不读取 PFX 密码，也不把凭据写入构建元数据。
import { spawnSync } from "node:child_process";

export function signWindowsArtifact(file) {
  const certificate = process.env.FLAMESENSE_SIGN_CERT_THUMBPRINT;
  if (!certificate) return false;
  if (!/^[a-f\d]{40}$/i.test(certificate)) throw new Error("签名证书指纹必须为 40 位十六进制值。");
  const timestamp = process.env.FLAMESENSE_SIGN_TIMESTAMP;
  if (!timestamp || new URL(timestamp).protocol !== "https:") throw new Error("请设置 HTTPS 格式的 FLAMESENSE_SIGN_TIMESTAMP。");
  const tool = process.env.FLAMESENSE_SIGNTOOL || "signtool.exe";
  const result = spawnSync(tool,["sign","/sha1",certificate,"/fd","SHA256","/tr",timestamp,"/td","SHA256",file],{stdio:"inherit",windowsHide:true});
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error(`Windows 签名失败（退出码 ${result.status}）。`);
  return true;
}
