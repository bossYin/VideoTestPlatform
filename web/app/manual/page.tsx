"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

// 使用手册：平台功能和操作步骤。界面文案改了要同步改这里。

// 目录只列五个部分，每部分是一个框
const TOC: Array<[string, string]> = [
  ["start", "开始"],
  ["admin", "管理员准备"],
  ["text", "代码生成测评"],
  ["video", "视频生成测评"],
  ["faq", "常见问题"],
];

function useActivePart(): [string, (id: string) => void] {
  const [active, setActive] = useState(TOC[0][0]);

  useEffect(() => {
    function onScroll() {
      const doc = document.documentElement;
      // 滚到底时最后一部分可能到不了顶端，直接算最后一部分
      if (window.innerHeight + window.scrollY >= doc.scrollHeight - 4) {
        setActive(TOC[TOC.length - 1][0]);
        return;
      }
      // 吸顶标题区的下沿；某部分的第一节滚到它附近就算进入这一部分
      const headBottom = document.querySelector(".manual-head")?.getBoundingClientRect().bottom ?? 0;
      let current = TOC[0][0];
      for (const [id] of TOC) {
        const el = document.getElementById(id);
        if (el && el.getBoundingClientRect().top <= headBottom + 40) current = id;
      }
      setActive(current);
    }
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll);
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
    };
  }, []);

  return [active, setActive];
}

export default function ManualPage() {
  const [active, setActive] = useActivePart();

  return (
    <div className="shell">
      <div className="topbar manual-head">
        <div>
          <div className="eyebrow">管理 / 使用手册</div>
          <h1 className="title">使用手册</h1>
          <div className="subtitle">平台有哪些功能、每一步怎么操作</div>
        </div>
      </div>

      <div className="manual">
        <nav className="manual-toc" aria-label="手册目录">
          {TOC.map(([id, label]) => (
            <a
              key={id}
              href={"#" + id}
              className={active === id ? "active" : undefined}
              aria-current={active === id ? "true" : undefined}
              onClick={() => setActive(id)}
            >
              {label}
            </a>
          ))}
        </nav>

        <div className="manual-body stack">
          <section className="card manual-part" id="start">
            <h2 className="manual-part-title">开始</h2>

            <div className="manual-sub" id="overview">
              <h3 className="manual-sub-title">平台能做什么</h3>
              <p>
                本平台用来评测各家中转站提供的大模型服务：同一个模型在不同中转上能力是否打折、是否被偷换、速度和价格如何。分两个模块：
              </p>
              <ul>
                <li>
                  <b>代码生成测评</b>：用同一套代码题、工具调用题、长上下文题和 SVG 绘图题给各通道打分，形成长期榜单；同时和原厂成绩比较，检查中转有没有换模型、截断上下文或降智。
                </li>
                <li>
                  <b>视频生成测评</b>：一次填写提示词，按「平台 × 模型 × 条数」批量提交，自动下载落盘、实时显示进度，支持并排对比、自动检测和人工评分。
                </li>
              </ul>
              <p>
                名词约定：<b>中转（平台）</b>是提供接口的服务商；<b>通道</b>是「某个中转上的某个模型」；<b>参照</b>是官方原厂（A 级）或可信云（B 级）的通道，作为比较基准。
              </p>
              <h4>一般流程</h4>
              <ol>
                <li>管理员在「设置」里添加中转平台和模型。</li>
                <li>代码生成：先给参照通道跑一次完整档得到原厂基准，再跑各家中转，成绩自动进榜单。</li>
                <li>视频生成：在「新建测试」提交，到任务墙看结果，用对比和评分挑出好的平台。</li>
              </ol>
            </div>

            <div className="manual-sub" id="login">
              <h3 className="manual-sub-title">登录与账号</h3>
              <ul>
                <li>账号由管理员创建，平台不开放注册。</li>
                <li>第一次登录或密码被重置后，会被要求先修改密码，改完才能使用其他功能。</li>
                <li>连续输错密码会被临时锁定，稍后再试或请管理员重置。</li>
                <li>
                  角色分两种：<b>管理员</b>可以管理平台、密钥、模型和账号；<b>普通成员</b>只能提交测试、看结果、改自己的密码。
                </li>
                <li>
                  修改密码：<Link href="/settings?tab=account">设置 → 我的密码</Link>，输入当前密码和两次新密码后保存。
                </li>
                <li>退出登录：点左下角头像旁的退出按钮。</li>
              </ul>
            </div>
          </section>

          <section className="card manual-part" id="admin">
            <h2 className="manual-part-title">管理员准备</h2>

            <div className="manual-sub" id="providers">
              <h3 className="manual-sub-title">添加中转平台</h3>
              <ol>
                <li>
                  打开 <Link href="/settings?tab=providers">设置 → 中转平台</Link>，点「添加中转平台」。
                </li>
                <li>
                  填「平台名称」，在「接口类型」里选协议：视频生成有方舟兼容（通用）、OpenAI 视频格式、百度 VOD；代码生成有 OpenAI Chat、OpenAI Responses、Anthropic Messages。
                </li>
                <li>填「接口地址」（中转给的根地址，不含后面的接口路径）和密钥。鉴权头不是 Authorization: Bearer 的，改「鉴权请求头」和「密钥前缀」。</li>
                <li>按需调整并发数和超时时间。视频平台可勾选支持的参考素材，并写一句给投放同事的提示；代码平台一般保持开启流式，否则测不到首字延迟。</li>
                <li>保存后在平台列表点「测试连通」，不产生费用；代码平台会顺带列出上游可用的模型。</li>
              </ol>
              <p className="hint">密钥加密保存，页面上只显示尾号。已有平台不能在视频生成和代码生成之间切换类型。</p>
            </div>

            <div className="manual-sub" id="models">
              <h3 className="manual-sub-title">添加模型</h3>
              <ol>
                <li>
                  打开 <Link href="/settings?tab=models">设置 → 模型</Link>，点「添加模型」，选择所属平台。
                </li>
                <li>填「显示名称」和「上游模型名」（中转文档里的 model 参数）。</li>
                <li>
                  填「标准模型名」：不同平台上的同一个模型要填成一样，跨平台对比、榜单分组和真伪校验都靠它对应。
                </li>
                <li>
                  视频模型：选输入方式（文生 / 图生 / 参考生 / 不限）、计费方式和单价，勾选支持的比例、时长、分辨率。
                </li>
                <li>
                  代码模型：填上下文长度（官方标称值，长上下文题按它出题，不填按 272K）、是否支持工具和思考、输入输出单价；支持思考的可以设思考强度和预算；官方原厂或可信云的通道标记为 A / B 级参照。
                </li>
              </ol>
            </div>

            <div className="manual-sub" id="users">
              <h3 className="manual-sub-title">管理账号</h3>
              <ol>
                <li>
                  打开 <Link href="/settings?tab=users">设置 → 账号</Link>，点「新建账号」。
                </li>
                <li>填登录名、姓名、初始密码，选角色（管理员或普通成员）。</li>
                <li>把登录名和初始密码告诉对方，对方首次登录时会被要求改密。</li>
                <li>在列表里可以重置密码、停用或重新启用账号。</li>
              </ol>
            </div>
          </section>

          <section className="card manual-part" id="text">
            <h2 className="manual-part-title">代码生成测评</h2>

            <div className="manual-sub" id="text-new">
              <h3 className="manual-sub-title">新建测评</h3>
              <ol>
                <li>
                  点左侧「代码生成 → <Link href="/text/new">新建测评</Link>」。
                </li>
                <li>
                  选题库和档位：
                  <ul>
                    <li><b>快速档</b>：题少、便宜，用于日常巡检，成绩仅供参考，不进榜单。</li>
                    <li><b>完整档</b>：正式成绩，只有完整档的成绩进榜单。</li>
                    <li><b>绘图</b>：只画 SVG（鹈鹕骑自行车等 3 道题），几分钟出图；不算能力分，画的图进榜单的画廊。</li>
                    <li><b>挑题测</b>：自己勾选要测的题，适合复查某几道；在报告里看结果，不进榜单。</li>
                  </ul>
                </li>
                <li>在「要测的通道」里勾选要跑的通道，可以按模型、按中转筛选，或全选筛选结果。页面会提示哪些通道近期已经测过。</li>
                <li>需要原厂基准时，同时勾选该模型的参照通道；不勾也可以，系统会用榜单上已有的原厂基准比较。</li>
                <li>看页面底部的调用次数和费用预估，可选填名称，点「开始测评」。</li>
              </ol>
              <p className="hint">不支持思考的模型会跳过思考题，实际调用会略少；精确费用在建批次后显示。运行中可以取消，未发出的调用不再发送。</p>
            </div>

            <div className="manual-sub" id="text-report">
              <h3 className="manual-sub-title">看测评报告</h3>
              <p>
                在「代码生成 → <Link href="/text">历史记录</Link>」里点某次测评打开报告。报告按以下顺序展示：
              </p>
              <ul>
                <li><b>真伪校验</b>：和原厂比较，给出「模型被替换 / 上下文被截断 / 降智 / 可疑 / 无法判定 / 和原厂一致」，并列出证据。没有原厂基准时，和同模型的其他通道交叉对比。</li>
                <li><b>综合得分</b>：各类别得分带 95% 置信区间，通道之间逐题配对比较并分梯队。同一梯队里差距不显著。</li>
                <li><b>SVG 画廊</b>：各通道画的图并排展示，直观看差距，不计入能力分。</li>
                <li><b>代码题 / 工具调用 / 长上下文得分</b>：按题型和难度汇总；长上下文给出有效上下文长度。</li>
                <li><b>逐题通过率</b>和<b>校准结果</b>：用于判断哪些题有区分度、该保留还是删掉。</li>
                <li><b>指纹对比</b>：分词指纹、思考过程是否被去掉、是否返回缓存、模型名是否被改写。</li>
                <li><b>性能与计费</b>：首字延迟 P50 / P90、输出速度、错误分布、费用和输出用量倍率。</li>
              </ul>
            </div>

            <div className="manual-sub" id="leaderboard">
              <h3 className="manual-sub-title">看榜单</h3>
              <ol>
                <li>
                  点左侧「<Link href="/leaderboard">榜单</Link>」。顶部是各模型原厂的成绩和它画的 SVG。
                </li>
                <li>下方表格是同一题库版本下每个通道最近一次的完整档成绩。可切换题库版本，按模型、按中转筛选。</li>
                <li>用「排序」切换按综合分、单类能力、速度或成本排名，前三名用金、银、铜奖杯标出。</li>
                <li>测过多次的通道点「历史 N 次」可展开以往的成绩。</li>
                <li>
                  「历史趋势」看一个模型的各个通道分数怎么变；「模型对比」把不同模型放在一张图里。竖线是改题，前后的分数不能直接比；竖杠是误差范围，越长越不确定。
                </li>
              </ol>
              <p className="hint">看梯队比看名次可靠：同一梯队里差距不显著，可以按速度和价格挑。成绩超过 30 天会标灰，建议重新测一次。新接入的通道只跑它自己就能上榜。</p>
            </div>
          </section>

          <section className="card manual-part" id="video">
            <h2 className="manual-part-title">视频生成测评</h2>

            <div className="manual-sub" id="video-new">
              <h3 className="manual-sub-title">新建测试</h3>
              <ol>
                <li>
                  点左侧「视频生成 → <Link href="/workbench">新建测试</Link>」。
                </li>
                <li>勾选要测的平台和模型，可以多选，每个组合都会生成。</li>
                <li>
                  写提示词，也可以从提示词库选：点「使用」带出这条的素材和规格；勾选几条点「一起测这几条」，每条各用自己的素材。写好的提示词可以存入提示词库，测完的结果也能在任务详情里存入。
                </li>
                <li>
                  需要参考素材时，上传或粘贴参考图、首尾帧或参考视频。不支持该素材的平台会自动取消勾选并提示；首帧 / 尾帧模式下不能再加参考图或参考视频。
                </li>
                <li>设置比例、时长、分辨率和每个组合生成的条数；建议保留「各平台使用相同的随机种子」。</li>
                <li>查看任务数、预估费用和耗时，点「开始生成」，自动跳转到任务墙。</li>
              </ol>
            </div>

            <div className="manual-sub" id="video-wall">
              <h3 className="manual-sub-title">任务墙与评分</h3>
              <ul>
                <li>
                  在「视频生成 → <Link href="/runs">历史批次</Link>」里点「任务墙」，可看实时进度、各阶段耗时和失败原因。
                </li>
                <li>点任务卡片查看详情：文件大小、实际尺寸、码率，以及自动检测结果（时长、分辨率、水印、文件或画面复用、计费核对等）。</li>
                <li>在详情里给视频打人工评分：画面质量、动作自然、主体一致、可用性，点「保存评分」。</li>
                <li>失败的任务可以在卡片上单独重试，会再次计费。</li>
                <li>可以取消整个批次；已经提交到平台的任务，平台那边可能仍会生成并扣费。</li>
              </ul>
            </div>

            <div className="manual-sub" id="video-compare">
              <h3 className="manual-sub-title">并排对比</h3>
              <ol>
                <li>在历史批次里点「对比」，或在任务墙页面点「对比」按钮。</li>
                <li>在上方选择 1 到 4 条视频，它们会同步播放。</li>
                <li>用播放条逐帧前进后退、0.25x 慢放；拖动画面查看局部，双击复位。</li>
                <li>下方元数据表对比分辨率、时长、比例、耗时和计费方式，并汇总检测结论。</li>
              </ol>
            </div>
          </section>

          <section className="card manual-part" id="faq">
            <h2 className="manual-part-title">常见问题</h2>
            <div className="manual-sub">
              <h4>新建页提示没有可用平台或模型？</h4>
              <p>需要管理员先在「设置」里添加对应类型的中转平台和模型，并点「测试连通」确认密钥可用。</p>
              <h4>为什么我的成绩没进榜单？</h4>
              <p>只有完整档的成绩进榜单；快速档和挑题测不进，绘图档只把画的图放进画廊。榜单按题库版本区分，切到对应版本再看。</p>
              <h4>真伪校验显示「无法判定」？</h4>
              <p>没有原厂基准，同模型的其他通道也不足 2 个，无从比较。给该模型的参照通道跑一次完整档即可，不影响上榜。</p>
              <h4>上传的参考视频提交失败？</h4>
              <p>上传的视频要靠平台的公网地址让上游下载，管理员没配置时请改用粘贴视频链接。</p>
              <h4>普通成员看不到平台和模型设置？</h4>
              <p>平台、密钥、模型和账号只有管理员能管理，普通成员在设置里只能修改自己的密码。</p>
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
