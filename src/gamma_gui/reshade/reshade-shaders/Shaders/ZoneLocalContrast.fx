/*
	ZoneLocalContrast: more contrast between a pixel and its wide surroundings.

	SPDX-License-Identifier: GPL-3.0-only

	The effect compares the luma of each pixel with a wide blur of the luma. Lighter pixels get lighter and
	darker pixels get darker. The blur runs at a quarter of the size, so the cost is low. The change is largest
	in the middle tones. It fades out in deep shadows, where it would lose detail, and towards white.
*/

#include "ReShade.fxh"

uniform float Strength <
	ui_type = "slider";
	ui_min = 0.0; ui_max = 1.0;
	ui_tooltip = "The size of the change. 0 turns the effect off.";
> = 0.13;

uniform float Darken <
	ui_type = "slider";
	ui_min = 0.0; ui_max = 2.0;
	ui_tooltip = "How much pixels that are darker than their surroundings change, compared with lighter ones.";
> = 1.04;

uniform float Radius <
	ui_type = "slider";
	ui_min = 4.0; ui_max = 32.0;
	ui_tooltip = "The width of the blur in pixels of a 1080p screen. Larger screens use more pixels.";
> = 26.0;

uniform float ShadowLimit <
	ui_type = "slider";
	ui_min = 0.0; ui_max = 0.5;
	ui_tooltip = "Darker pixels than this do not change.";
> = 0.138;

uniform float HighlightFade <
	ui_type = "slider";
	ui_min = 0.0; ui_max = 1.0;
	ui_tooltip = "The luma where the change starts to fade towards white.";
> = 0.32;

namespace ZoneLocalContrast
{
	static const float3 LumaWeights = float3(0.2126, 0.7152, 0.0722);
	static const float2 BlurPixel = 4.0 * BUFFER_PIXEL_SIZE;

	// Enough samples for three times the widest useful radius at each screen size.
	static const int BlurPairs = 2 + 10 * BUFFER_HEIGHT / 1080;

	// Half floats, because the steps of an 8-bit blur would be visible in smooth skies.
	texture LumaTexture { Width = BUFFER_WIDTH / 4; Height = BUFFER_HEIGHT / 4; Format = R16F; };
	texture BlurTexture { Width = BUFFER_WIDTH / 4; Height = BUFFER_HEIGHT / 4; Format = R16F; };
	sampler LumaSampler { Texture = LumaTexture; };
	sampler BlurSampler { Texture = BlurTexture; };

	float Shrink(float4 position : SV_Position, float2 uv : TexCoord) : SV_Target
	{
		// Four linear samples cover all 16 pixels.
		float3 sum = tex2D(ReShade::BackBuffer, uv + BUFFER_PIXEL_SIZE * float2(-1.0, -1.0)).rgb;
		sum += tex2D(ReShade::BackBuffer, uv + BUFFER_PIXEL_SIZE * float2(1.0, -1.0)).rgb;
		sum += tex2D(ReShade::BackBuffer, uv + BUFFER_PIXEL_SIZE * float2(-1.0, 1.0)).rgb;
		sum += tex2D(ReShade::BackBuffer, uv + BUFFER_PIXEL_SIZE * float2(1.0, 1.0)).rgb;

		return dot(sum * 0.25, LumaWeights);
	}

	float Blur(sampler source, float2 uv, float2 direction)
	{
		const float sigma = max(Radius * BUFFER_HEIGHT / 1080.0 / 4.0, 0.5);
		const float falloff = -0.5 / (sigma * sigma);
		float sum = tex2Dlod(source, float4(uv, 0.0, 0.0)).x;
		float total = 1.0;

		for (int i = 0; i < BlurPairs; i++)
		{
			// One linear sample between two pixels reads both of them with the right weights.
			const float near = 2.0 * i + 1.0;
			const float far = near + 1.0;
			const float nearWeight = exp(near * near * falloff);
			const float farWeight = exp(far * far * falloff);
			const float weight = nearWeight + farWeight;
			const float2 offset = direction * (near + farWeight / max(weight, 1e-6));

			sum += weight * tex2Dlod(source, float4(uv + offset, 0.0, 0.0)).x;
			sum += weight * tex2Dlod(source, float4(uv - offset, 0.0, 0.0)).x;
			total += 2.0 * weight;
		}

		return sum / total;
	}

	float BlurRows(float4 position : SV_Position, float2 uv : TexCoord) : SV_Target
	{
		return Blur(LumaSampler, uv, float2(BlurPixel.x, 0.0));
	}

	float BlurColumns(float4 position : SV_Position, float2 uv : TexCoord) : SV_Target
	{
		return Blur(BlurSampler, uv, float2(0.0, BlurPixel.y));
	}

	float3 Apply(float4 position : SV_Position, float2 uv : TexCoord) : SV_Target
	{
		const float3 color = tex2D(ReShade::BackBuffer, uv).rgb;
		const float luma = dot(color, LumaWeights);
		float detail = luma - tex2D(LumaSampler, uv).x;
		detail *= detail < 0.0 ? Darken : 1.0;

		const float shadows = smoothstep(ShadowLimit, ShadowLimit + 0.05, luma);
		const float highlights = 1.0 - smoothstep(HighlightFade, 1.0, luma);

		// This curve is 1 for middle grey and 0 for black and white, so no channel clips.
		const float3 tones = 4.0 * color * (1.0 - color);

		return saturate(color + Strength * detail * shadows * highlights * tones);
	}

	technique ZoneLocalContrast <
		ui_label = "Zone Local Contrast";
		ui_tooltip = "More contrast between objects and their surroundings.";
	>
	{
		pass
		{
			VertexShader = PostProcessVS;
			PixelShader = Shrink;
			RenderTarget = LumaTexture;
		}
		pass
		{
			VertexShader = PostProcessVS;
			PixelShader = BlurRows;
			RenderTarget = BlurTexture;
		}
		pass
		{
			VertexShader = PostProcessVS;
			PixelShader = BlurColumns;
			RenderTarget = LumaTexture;
		}
		pass
		{
			VertexShader = PostProcessVS;
			PixelShader = Apply;
		}
	}
}
