import edu.mit.csail.sdg.alloy4.Err;
import edu.mit.csail.sdg.alloy4.ErrorFatal;
import edu.mit.csail.sdg.ast.*;
import edu.mit.csail.sdg.parser.Macro;

import java.util.ArrayList;
import java.util.List;

/**
 * Rewrites an Alloy expression into a canonical equivalent expression, so that
 * formulas that differ only by the rules below end up with the same shape.
 * Every rule preserves the meaning of the formula.
 *
 * Rules:
 * <ul>
 * <li>NOOP wrappers are removed.</li>
 * <li>Nested and/or (binary or list) are flattened into a single list, and the
 * operands sorted.</li>
 * <li>Operands of the commutative operators = != &amp; + iplus mul iff are
 * sorted.</li>
 * <li>a &gt; b and a &gt;= b become b &lt; a and b &lt;= a, and a !op b becomes
 * !(a op b).</li>
 * <li>Directly nested all/all or some/some quantifiers are merged into one.
 * Other nested quantifiers (one, lone, no, sum, comprehension) are NOT merged,
 * since "one a | one b | F" is not equivalent to "one a, b | F".</li>
 * </ul>
 *
 * Operands are sorted by their {@link ExprSerializer} string, computed in the
 * scope of the enclosing binders, so the order does not depend on the names of
 * bound variables.
 *
 * This differs from edu.mit.csail.sdg.ast.ExprNormalizer, which also merges
 * nested quantifiers of the kinds one, lone and no.
 */
public class ExprCanonicalizer extends VisitReturn<Expr> {

    // tracks the binders in scope, for sorting
    private final ExprSerializer scope = new ExprSerializer();

    public static Expr canonicalize(Expr expr) throws Err {
        return new ExprCanonicalizer().visitThis(expr);
    }

    private String key(Expr e) throws Err {
        return scope.visitThis(e);
    }

    private List<Expr> sorted(List<Expr> parts) throws Err {
        List<String> keys = new ArrayList<>();
        List<Integer> order = new ArrayList<>();
        for (int i = 0; i < parts.size(); i++) {
            keys.add(key(parts.get(i)));
            order.add(i);
        }
        order.sort((a, b) -> keys.get(a).compareTo(keys.get(b)));
        List<Expr> out = new ArrayList<>();
        for (int i : order)
            out.add(parts.get(i));
        return out;
    }

    private static Expr strip(Expr e) {
        while (e instanceof ExprUnary && ((ExprUnary) e).op == ExprUnary.Op.NOOP)
            e = ((ExprUnary) e).sub;
        return e;
    }

    // collects the canonical operands of a nested and/or, whatever node kind it uses
    private void collect(Expr e, boolean and, List<Expr> out) throws Err {
        e = strip(e);
        if (e instanceof ExprBinary) {
            ExprBinary b = (ExprBinary) e;
            if (b.op == (and ? ExprBinary.Op.AND : ExprBinary.Op.OR)) {
                collect(b.left, and, out);
                collect(b.right, and, out);
                return;
            }
        } else if (e instanceof ExprList) {
            ExprList l = (ExprList) e;
            if (l.op == (and ? ExprList.Op.AND : ExprList.Op.OR)) {
                for (Expr a : l.args)
                    collect(a, and, out);
                return;
            }
        }
        out.add(visitThis(e));
    }

    private Expr connective(Expr x, boolean and) throws Err {
        List<Expr> parts = new ArrayList<>();
        collect(x, and, parts);
        if (parts.size() == 1)
            return parts.get(0);
        return ExprList.make(x.pos, x.closingBracket, and ? ExprList.Op.AND : ExprList.Op.OR, sorted(parts));
    }

    @Override
    public Expr visit(ExprBinary x) throws Err {
        if (x.op == ExprBinary.Op.AND || x.op == ExprBinary.Op.OR)
            return connective(x, x.op == ExprBinary.Op.AND);
        Expr left = visitThis(x.left);
        Expr right = visitThis(x.right);
        String name = x.op.name();
        if (name.startsWith("NOT_"))
            return ExprUnary.Op.NOT.make(x.pos, binary(ExprBinary.Op.valueOf(name.substring(4)), x, left, right));
        return binary(x.op, x, left, right);
    }

    private Expr binary(ExprBinary.Op op, ExprBinary x, Expr left, Expr right) throws Err {
        switch (op) {
            case GT :
                return ExprBinary.Op.LT.make(x.pos, x.closingBracket, right, left);
            case GTE :
                return ExprBinary.Op.LTE.make(x.pos, x.closingBracket, right, left);
            case EQUALS :
            case NOT_EQUALS :
            case IFF :
            case INTERSECT :
            case PLUS :
            case IPLUS :
            case MUL :
                if (key(left).compareTo(key(right)) > 0)
                    return op.make(x.pos, x.closingBracket, right, left);
                return op.make(x.pos, x.closingBracket, left, right);
            default :
                return op.make(x.pos, x.closingBracket, left, right);
        }
    }

    @Override
    public Expr visit(ExprList x) throws Err {
        if (x.op == ExprList.Op.AND || x.op == ExprList.Op.OR)
            return connective(x, x.op == ExprList.Op.AND);
        List<Expr> args = new ArrayList<>();
        for (Expr e : x.args)
            args.add(visitThis(e));
        return ExprList.make(x.pos, x.closingBracket, x.op, args);
    }

    @Override
    public Expr visit(ExprCall x) throws Err {
        List<Expr> args = new ArrayList<>();
        for (Expr e : x.args)
            args.add(visitThis(e));
        return ExprCall.make(x.pos, x.closingBracket, x.fun, args, x.extraWeight);
    }

    @Override
    public Expr visit(ExprConstant x) throws Err {
        return x;
    }

    @Override
    public Expr visit(ExprITE x) throws Err {
        return ExprITE.make(x.pos, visitThis(x.cond), visitThis(x.left), visitThis(x.right));
    }

    @Override
    public Expr visit(ExprLet x) throws Err {
        Expr bound = visitThis(x.expr);
        scope.bind(x.var.label);
        Expr body = visitThis(x.sub);
        scope.unbind(1);
        return ExprLet.make(x.pos, x.var, bound, body);
    }

    @Override
    public Expr visit(ExprQt x) throws Err {
        List<Decl> decls = new ArrayList<>();
        int pushed = 0;
        for (Decl d : x.decls) {
            decls.add(new Decl(d.isPrivate, d.disjoint, d.disjoint2, d.isVar, d.names, visitThis(d.expr)));
            pushed += scope.bind(d);
        }
        Expr sub = visitThis(x.sub);
        scope.unbind(pushed);
        boolean mergeable = x.op == ExprQt.Op.ALL || x.op == ExprQt.Op.SOME;
        if (mergeable && sub instanceof ExprQt && ((ExprQt) sub).op == x.op) {
            ExprQt inner = (ExprQt) sub;
            decls.addAll(inner.decls);
            sub = inner.sub;
        }
        return x.op.make(x.pos, x.closingBracket, decls, sub);
    }

    @Override
    public Expr visit(ExprUnary x) throws Err {
        Expr sub = visitThis(x.sub);
        if (x.op == ExprUnary.Op.NOOP)
            return sub;
        return x.op.make(x.pos, sub);
    }

    @Override
    public Expr visit(ExprVar x) throws Err {
        return x;
    }

    @Override
    public Expr visit(Sig x) throws Err {
        return x;
    }

    @Override
    public Expr visit(Sig.Field x) throws Err {
        return x;
    }

    @Override
    public Expr visit(Func x) throws Err {
        throw new ErrorFatal("Func is not an expression");
    }

    @Override
    public Expr visit(Assert x) throws Err {
        throw new ErrorFatal("Assert is not an expression");
    }

    @Override
    public Expr visit(Macro x) throws Err {
        throw new ErrorFatal("Unexpanded macro " + x.getClass().getSimpleName());
    }
}
